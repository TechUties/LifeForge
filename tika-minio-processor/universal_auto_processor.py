#!/usr/bin/env python3
"""
Universal MinIO Auto-Processing Pipeline
Automatically watches MinIO bucket and processes any supported file type
"""

import os
import time
import logging
from pathlib import Path
from universal_processor import UniversalMinIOProcessor

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class UniversalMinIOWatcher:
    """Watches MinIO bucket(s) for new files and processes them automatically"""
    
    def __init__(self, processor: UniversalMinIOProcessor, check_interval: int = 10, watch_buckets: list = None):
        self.processor = processor
        self.check_interval = check_interval
        self.processed_files = set()
        self.failed_files = {}  # file_id -> {"count": int, "next_retry_at": epoch, "last_error": str}
        # Safety net: 0 = unlimited. Default 8 so permanent store bugs cannot spin forever.
        self.max_file_attempts = int(os.getenv("PROCESSOR_MAX_FILE_ATTEMPTS", "8"))
        self.retry_backoff_seconds = int(os.getenv("PROCESSOR_RETRY_BACKOFF_SECONDS", "30"))
        self._scan_cycles = 0
        
        # Support multiple buckets (comma-separated string or list)
        if watch_buckets is None:
            # Parse from environment or use single bucket
            buckets_env = os.getenv("WATCH_BUCKETS", "")
            if buckets_env:
                self.watch_buckets = [b.strip() for b in buckets_env.split(",") if b.strip()]
            else:
                self.watch_buckets = [processor.uploads_bucket]
        elif isinstance(watch_buckets, str):
            self.watch_buckets = [b.strip() for b in watch_buckets.split(",") if b.strip()]
        else:
            self.watch_buckets = watch_buckets if watch_buckets else [processor.uploads_bucket]
        
        logger.info(f"👀 Watching buckets: {', '.join(self.watch_buckets)}")
        
    def check_for_new_files(self) -> list:
        """Check all watched MinIO buckets for new files to process.

        Returns list of (bucket, object_key, reason) for objects that still need work.
        Already-extracted siblings are marked processed in-memory and skipped quietly.
        """
        all_new_files = []
        skip_counts = {}
        
        for bucket in self.watch_buckets:
            try:
                continuation_token = None
                while True:
                    kwargs = {'Bucket': bucket}
                    if continuation_token:
                        kwargs['ContinuationToken'] = continuation_token
                    response = self.processor.s3_client.list_objects_v2(**kwargs)

                    for obj in response.get('Contents', []):
                        object_key = obj['Key']
                        file_id = f"{bucket}:{object_key}"

                        def _count(reason: str):
                            skip_counts[reason] = skip_counts.get(reason, 0) + 1

                        # Skip already processed files (in-memory)
                        if file_id in self.processed_files:
                            _count('memory_processed')
                            continue

                        # Respect retry backoff for previously failed files.
                        fail_state = self.failed_files.get(file_id)
                        if fail_state and time.time() < float(fail_state.get("next_retry_at", 0)):
                            _count('retry_backoff')
                            continue

                        # Skip .txt files (processed outputs)
                        if object_key.lower().endswith('.txt'):
                            _count('txt_output')
                            continue

                        # Skip lock/temp files
                        if any(object_key.lower().endswith(ext) for ext in ['.lock', '.tmp', '.swp', '.processed']):
                            _count('temp_file')
                            continue

                        # Skip dotfiles (.gitkeep, .DS_Store) and empty objects: Tika rejects
                        # them (422) and they would otherwise be retried forever.
                        if object_key.rsplit('/', 1)[-1].startswith('.') or obj.get('Size', 0) == 0:
                            self.processed_files.add(file_id)
                            _count('dot_or_empty')
                            continue

                        # Check if file type is supported
                        file_type, _ = self.processor._get_file_type(object_key)
                        if file_type == 'skip':
                            _count('unsupported_ext')
                            continue

                        # Durable skip: sibling extract already present (+ optional etag).
                        # Temporarily point processor at this bucket for the check.
                        original_uploads = self.processor.uploads_bucket
                        original_processed = self.processor.processed_bucket
                        self.processor.uploads_bucket = bucket
                        self.processor.processed_bucket = bucket
                        try:
                            source_etag = obj.get('ETag')
                            already, reason = self.processor.already_processed(
                                object_key, source_etag=source_etag
                            )
                        finally:
                            self.processor.uploads_bucket = original_uploads
                            self.processor.processed_bucket = original_processed

                        if already:
                            self.processed_files.add(file_id)
                            self.failed_files.pop(file_id, None)
                            _count(f'skip_{reason.split(":")[0]}')
                            # Structured skip log (sampled to avoid spam on large buckets)
                            sample_n = skip_counts.get(f'skip_{reason.split(":")[0]}', 0)
                            if sample_n <= 5 or sample_n % 50 == 0:
                                logger.info(
                                    "⏭️  Skip reason=%s bucket=%s key=%s",
                                    reason, bucket, object_key,
                                )
                            continue

                        all_new_files.append((bucket, object_key, reason))

                    if response.get('IsTruncated'):
                        continuation_token = response.get('NextContinuationToken')
                    else:
                        break

            except Exception as e:
                logger.error(f"❌ Error checking bucket '{bucket}' for new files: {e}")
                continue

        # Always log the first scan; afterward only when there is work or every 30th idle scan.
        self._scan_cycles += 1
        if all_new_files or self._scan_cycles == 1 or self._scan_cycles % 30 == 0:
            logger.info(
                "📋 Scan summary: to_process=%s skips=%s",
                len(all_new_files),
                dict(sorted(skip_counts.items())),
            )

        return all_new_files
    
    def process_new_files(self):
        """Process any new files found in watched buckets"""
        new_files = self.check_for_new_files()
        
        if not new_files:
            return
        
        logger.info(f"🔄 Found {len(new_files)} new file(s) to process")
        
        for bucket, object_key, discover_reason in new_files:
            file_id = f"{bucket}:{object_key}"
            logger.info(
                "🔄 Processing: %s/%s (discover=%s)",
                bucket, object_key, discover_reason,
            )
            
            try:
                original_uploads = self.processor.uploads_bucket
                original_processed = self.processor.processed_bucket
                self.processor.uploads_bucket = bucket
                self.processor.processed_bucket = bucket
                
                success = self.processor.process_file_from_minio(object_key)
                
                self.processor.uploads_bucket = original_uploads
                self.processor.processed_bucket = original_processed
                
                if success:
                    logger.info(f"✅ Successfully processed: {bucket}/{object_key}")
                    self.processed_files.add(file_id)
                    # Remove from failed files if it was there
                    self.failed_files.pop(file_id, None)
                else:
                    # Track failed files
                    state = self.failed_files.setdefault(file_id, {"count": 0, "next_retry_at": 0.0})
                    state["count"] = int(state.get("count", 0)) + 1
                    state["next_retry_at"] = time.time() + self.retry_backoff_seconds
                    attempts = int(state["count"])

                    if self.max_file_attempts > 0 and attempts >= self.max_file_attempts:
                        logger.error(
                            f"❌ Failed to process {bucket}/{object_key} after {attempts} attempts; "
                            f"max attempts reached, skipping permanently"
                        )
                        self.processed_files.add(file_id)
                        self.failed_files.pop(file_id, None)
                    else:
                        max_hint = f"/{self.max_file_attempts}" if self.max_file_attempts > 0 else "/unlimited"
                        logger.warning(
                            f"⚠️ Processing failed for {bucket}/{object_key} (attempt {attempts}{max_hint}); "
                            f"will retry in {self.retry_backoff_seconds}s"
                        )
                        
            except Exception as e:
                logger.error(f"❌ Exception processing {bucket}/{object_key}: {e}")
                state = self.failed_files.setdefault(file_id, {"count": 0, "next_retry_at": 0.0})
                state["count"] = int(state.get("count", 0)) + 1
                state["next_retry_at"] = time.time() + self.retry_backoff_seconds
                if self.max_file_attempts > 0 and int(state["count"]) >= self.max_file_attempts:
                    logger.error(
                        "❌ Exception retries exhausted for %s/%s; skipping permanently",
                        bucket, object_key,
                    )
                    self.processed_files.add(file_id)
                    self.failed_files.pop(file_id, None)
    
    def print_stats(self):
        """Print processing statistics"""
        try:
            stats = self.processor.get_processing_stats()
            logger.info("📊 Processing Statistics:")
            logger.info(f"   Total processed: {stats.get('total_processed', 0)}")
            logger.info(f"   Total size: {stats.get('total_size', 0) / 1024 / 1024:.2f} MB")
            logger.info(f"   By method: {stats.get('by_method', {})}")
            logger.info(
                "   In-memory: marked_done=%s pending_retry=%s",
                len(self.processed_files),
                len(self.failed_files),
            )
        except Exception as e:
            logger.warning(f"⚠️ Could not get stats: {e}")


def main():
    """Start the universal auto-processing pipeline"""
    logger.info("🚀 Starting Universal MinIO Auto-Processing Pipeline")
    logger.info("=" * 60)
    
    # Initialize processor
    try:
        processor = UniversalMinIOProcessor()
    except Exception as e:
        logger.error(f"❌ Failed to initialize processor: {e}")
        return
    
    # Setup watcher with multi-bucket support
    check_interval = int(os.getenv("CHECK_INTERVAL", "10"))
    watch_buckets_env = os.getenv("WATCH_BUCKETS", "")
    watch_buckets = [b.strip() for b in watch_buckets_env.split(",") if b.strip()] if watch_buckets_env else None
    watcher = UniversalMinIOWatcher(processor, check_interval=check_interval, watch_buckets=watch_buckets)
    
    logger.info(f"👀 Watching MinIO bucket(s) for new files")
    logger.info(f"📁 Watched buckets: {', '.join(watcher.watch_buckets)}")
    logger.info(f"📁 Processed bucket: {processor.processed_bucket}")
    logger.info(f"⏱️  Check interval: {check_interval} seconds")
    logger.info(f"🔧 Tika URL: {processor.tika_url}")
    logger.info(
        "🛡️  Max file attempts: %s (0=unlimited)",
        watcher.max_file_attempts,
    )
    logger.info("=" * 60)
    
    # Print initial stats
    watcher.print_stats()
    
    # Health check counter
    health_check_counter = 0
    
    try:
        while True:
            # Process new files
            watcher.process_new_files()
            
            # Periodic health check and stats (every 60 checks)
            health_check_counter += 1
            if health_check_counter >= 60:
                health_check_counter = 0
                processor._check_tika_health()
                watcher.print_stats()
            
            # Sleep before next check
            time.sleep(check_interval)
            
    except KeyboardInterrupt:
        logger.info("🛑 Stopping Universal MinIO processor...")
        watcher.print_stats()
    except Exception as e:
        logger.error(f"❌ Fatal error in main loop: {e}")
        raise


if __name__ == "__main__":
    main()
