#!/usr/bin/env python3
"""
Universal MinIO File Processing Pipeline
Handles any file type with appropriate processing:
- PDFs: Tika with OCR
- Office docs: Tika (Word, Excel, PowerPoint)
- Images: Tika OCR + metadata
- Text files: Direct extraction
- Archives: Extraction + recursive processing
- Audio/Video: Metadata extraction (transcription can be added)
"""

import os
import time
import json
import logging
import requests
import boto3
import mimetypes
import zipfile
import tarfile
import io
from pathlib import Path
import socket
from typing import Optional, Dict, Any, List, Tuple
from urllib.parse import quote
from datetime import datetime
from botocore.exceptions import ClientError

# Status file location (shared with helper API)
STATUS_FILE = '/tmp/tika-processing-status.json'

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Supported file extensions and their processing methods
SUPPORTED_EXTENSIONS = {
    # Documents
    '.pdf': 'tika',
    '.doc': 'tika',
    '.docx': 'tika',
    '.xls': 'tika',
    '.xlsx': 'tika',
    '.ppt': 'tika',
    '.pptx': 'tika',
    '.odt': 'tika',
    '.ods': 'tika',
    '.odp': 'tika',
    '.rtf': 'tika',
    '.epub': 'tika',
    '.mobi': 'tika',
    
    # Text files
    '.txt': 'text',
    '.md': 'text',
    '.csv': 'text',
    '.json': 'text',
    '.xml': 'text',
    '.html': 'text',
    '.htm': 'text',
    '.log': 'text',
    
    # Images (OCR + metadata)
    '.jpg': 'tika',
    '.jpeg': 'tika',
    '.png': 'tika',
    '.gif': 'tika',
    '.bmp': 'tika',
    '.tiff': 'tika',
    '.tif': 'tika',
    '.webp': 'tika',
    
    # Archives
    '.zip': 'archive',
    '.tar': 'archive',
    '.tar.gz': 'archive',
    '.tgz': 'archive',
}

# Skip these extensions (already processed or not processable)
SKIP_EXTENSIONS = {
    '.txt',  # Already processed output
    '.processed',  # Status files
    '.lock',  # Lock files
    '.tmp',  # Temporary files
    '.swp',  # Swap files
}


class UniversalMinIOProcessor:
    """Universal file processor for MinIO with support for multiple file types"""
    
    def __init__(self,
                 tika_url: Optional[str] = None,
                 minio_endpoint: Optional[str] = None,
                 minio_access_key: Optional[str] = None,
                 minio_secret_key: Optional[str] = None,
                 uploads_bucket: Optional[str] = None,
                 processed_bucket: Optional[str] = None,
                 max_retries: int = 3,
                 retry_delay: int = 5):
        
        # Resolve configuration from function args or environment variables
        self.tika_url = tika_url or os.getenv("TIKA_URL", "http://tika:9998")
        minio_endpoint = minio_endpoint or os.getenv("MINIO_ENDPOINT", "minio:9000")
        minio_access_key = minio_access_key or os.getenv("MINIO_ACCESS_KEY", "admin")
        minio_secret_key = minio_secret_key or os.getenv("MINIO_SECRET_KEY")
        if not minio_secret_key:
            raise RuntimeError("MINIO_SECRET_KEY is required")
        self.uploads_bucket = uploads_bucket or os.getenv("UPLOADS_BUCKET", "tika-pipe")
        self.processed_bucket = processed_bucket or os.getenv("PROCESSED_BUCKET", "tika-pipe")
        self.max_retries = int(os.getenv("PROCESSOR_MAX_RETRIES", str(max_retries)))
        self.retry_delay = int(os.getenv("PROCESSOR_RETRY_DELAY_SECONDS", str(retry_delay)))
        # Keep processing responsive: OCR can be very slow on scanned PDFs.
        # Default off for PDFs unless explicitly enabled via env.
        self.enable_pdf_ocr = os.getenv("PDF_ENABLE_OCR", "true").strip().lower() in {"1", "true", "yes", "on"}
        self.enable_image_ocr = os.getenv("IMAGE_ENABLE_OCR", "true").strip().lower() in {"1", "true", "yes", "on"}
        self.tika_timeout_no_ocr = int(os.getenv("TIKA_TIMEOUT_NO_OCR_SECONDS", "120"))
        self.tika_timeout_ocr = int(os.getenv("TIKA_TIMEOUT_OCR_SECONDS", "300"))
        self.tika_metadata_timeout_no_ocr = int(os.getenv("TIKA_METADATA_TIMEOUT_NO_OCR_SECONDS", "30"))
        self.tika_metadata_timeout_ocr = int(os.getenv("TIKA_METADATA_TIMEOUT_OCR_SECONDS", "120"))
        self.tika_timeout_max = int(os.getenv("TIKA_TIMEOUT_MAX_SECONDS", "3600"))
        self.tika_timeout_per_mb_no_ocr = float(os.getenv("TIKA_TIMEOUT_PER_MB_NO_OCR_SECONDS", "1.5"))
        self.tika_timeout_per_mb_ocr = float(os.getenv("TIKA_TIMEOUT_PER_MB_OCR_SECONDS", "4.0"))
        self.pdf_ocr_fallback_enabled = os.getenv("PDF_OCR_FALLBACK_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
        self.pdf_min_text_chars_without_ocr = int(os.getenv("PDF_MIN_TEXT_CHARS_WITHOUT_OCR", "120"))
        
        # Normalize endpoint URL - resolve hostname to IP for boto3 compatibility
        # boto3 validates endpoint URLs and doesn't accept hostnames with underscores
        raw = minio_endpoint
        if raw.startswith("http://") or raw.startswith("https://"):
            raw = raw.split("://", 1)[1]
        host_port = raw
        if ':' in host_port:
            host, port = host_port.split(':', 1)
        else:
            host, port = host_port, '9000'
        
        # Resolve hostname to IP (required for boto3 endpoint validation)
        # Try multiple resolution methods for Docker network compatibility
        resolved_ip = None
        try:
            # Method 1: Standard DNS resolution
            resolved_ip = socket.gethostbyname(host)
            logger.debug(f"Resolved MinIO endpoint: {host} -> {resolved_ip}:{port}")
        except (socket.gaierror, OSError):
            # Method 2: Try with .local suffix (mDNS)
            try:
                resolved_ip = socket.gethostbyname(f"{host}.local")
                logger.debug(f"Resolved MinIO endpoint via .local: {host} -> {resolved_ip}:{port}")
            except (socket.gaierror, OSError):
                # Method 3: Use known Docker network IP (from docker-compose.yml)
                if host == 'minio':
                    resolved_ip = '172.20.0.21'  # Static IP from docker-compose
                    logger.info(f"Using static IP for MinIO: {resolved_ip}:{port}")
                else:
                    raise
        
        if resolved_ip:
            endpoint_url = f"http://{resolved_ip}:{port}"
        else:
            # Fallback: use hostname (may fail with boto3 validation)
            endpoint_url = f"http://{host}:{port}"
            logger.warning(f"⚠️ Using hostname directly (may cause boto3 validation issues): {endpoint_url}")

        # Initialize MinIO client
        self.s3_client = boto3.client(
            's3',
            endpoint_url=endpoint_url,
            aws_access_key_id=minio_access_key,
            aws_secret_access_key=minio_secret_key,
            region_name='us-east-1',
            use_ssl=endpoint_url.startswith("https")
        )
        
        # Ensure buckets exist
        self._ensure_buckets_exist()
        
        # Health check
        self._check_tika_health()
        
        # Initialize status tracking
        self._update_status(processing=False, current_file=None, progress=0, status='idle')
    
    def _ensure_buckets_exist(self):
        """Create buckets if they don't exist"""
        for bucket in [self.uploads_bucket, self.processed_bucket]:
            try:
                self.s3_client.head_bucket(Bucket=bucket)
                logger.info(f"✅ Bucket '{bucket}' exists")
            except ClientError:
                try:
                    self.s3_client.create_bucket(Bucket=bucket)
                    logger.info(f"✅ Created bucket '{bucket}'")
                except ClientError as e:
                    logger.error(f"❌ Failed to create bucket '{bucket}': {e}")
            except Exception as e:
                logger.warning(f"⚠️ Unexpected error checking bucket '{bucket}': {e}")
    
    def _check_tika_health(self):
        """Check if Tika service is available"""
        try:
            response = requests.get(f"{self.tika_url}/tika", timeout=5)
            if response.status_code == 200:
                logger.info("✅ Tika service is available")
                return True
            else:
                logger.warning(f"⚠️ Tika service returned status {response.status_code}")
                return False
        except Exception as e:
            logger.warning(f"⚠️ Tika service health check failed: {e}")
            return False
    
    def _update_status(self, processing: bool = False, current_file: Optional[str] = None, 
                       progress: int = 0, status: str = 'idle', error: Optional[str] = None):
        """Update processing status file for dashboard notifications (atomic write)"""
        try:
            status_data = {
                'processing': processing,
                'current_file': current_file,
                'progress': max(0, min(100, progress)),  # Clamp progress to 0-100
                'status': status,
                'error': error,
                'last_update': datetime.now().isoformat()
            }
            # Atomic write: write to temp file first, then rename
            temp_file = f"{STATUS_FILE}.tmp"
            with open(temp_file, 'w') as f:
                json.dump(status_data, f, indent=2)
            os.replace(temp_file, STATUS_FILE)  # Atomic on most filesystems
        except (IOError, OSError, json.JSONEncodeError) as e:
            logger.warning(f"⚠️ Failed to update status file: {e}")
        except Exception as e:
            logger.warning(f"⚠️ Unexpected error updating status file: {e}")
    
    def _get_file_type(self, filename: str) -> Tuple[str, Optional[str]]:
        """Determine file type and processing method"""
        path = Path(filename.lower())
        
        # Check for skip extensions
        if path.suffix in SKIP_EXTENSIONS:
            return 'skip', None
        
        # Check for known extensions
        for ext in sorted(SUPPORTED_EXTENSIONS.keys(), key=len, reverse=True):
            if filename.lower().endswith(ext):
                return SUPPORTED_EXTENSIONS[ext], ext
        
        # Try to guess from MIME type
        mime_type, _ = mimetypes.guess_type(filename)
        if mime_type:
            if mime_type.startswith('text/'):
                return 'text', path.suffix
            elif mime_type.startswith('image/'):
                return 'tika', path.suffix
            elif mime_type in ['application/pdf', 'application/msword', 
                               'application/vnd.openxmlformats-officedocument']:
                return 'tika', path.suffix
        
        # Unknown type - try Tika as fallback
        logger.warning(f"⚠️ Unknown file type for {filename}, attempting Tika processing")
        return 'tika', path.suffix
    
    def _process_with_tika(self, file_content: bytes, filename: str,
                          content_type: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Process file using Tika with staged fallbacks for large/complex documents."""
        try:
            if not content_type:
                mime_type, _ = mimetypes.guess_type(filename)
                content_type = mime_type or 'application/octet-stream'

            logger.info(f"🔄 Processing with Tika: {filename} ({content_type})")
            self._update_status(processing=True, current_file=filename, progress=10, status='processing')

            size_mb = max(1.0, len(file_content) / (1024.0 * 1024.0))

            def adaptive_timeout(base: int, per_mb: float) -> int:
                computed = int(base + (size_mb * per_mb))
                return max(base, min(computed, self.tika_timeout_max))

            stages: List[Dict[str, Any]] = []
            if content_type == 'application/pdf':
                stages.append({
                    "name": "pdf-no-ocr",
                    "use_ocr": False,
                    "timeout": adaptive_timeout(self.tika_timeout_no_ocr, self.tika_timeout_per_mb_no_ocr),
                })
                if self.enable_pdf_ocr and self.pdf_ocr_fallback_enabled:
                    stages.append({
                        "name": "pdf-ocr-fallback",
                        "use_ocr": True,
                        "timeout": adaptive_timeout(self.tika_timeout_ocr, self.tika_timeout_per_mb_ocr),
                    })
            elif content_type.startswith('image/'):
                stages.append({
                    "name": "image-ocr",
                    "use_ocr": self.enable_image_ocr,
                    "timeout": adaptive_timeout(self.tika_timeout_ocr, self.tika_timeout_per_mb_ocr),
                })
            else:
                stages.append({
                    "name": "default-no-ocr",
                    "use_ocr": False,
                    "timeout": adaptive_timeout(self.tika_timeout_no_ocr, self.tika_timeout_per_mb_no_ocr),
                })

            for stage_idx, stage in enumerate(stages, start=1):
                stage_name = str(stage["name"])
                use_ocr = bool(stage["use_ocr"])
                request_timeout = int(stage["timeout"])
                has_next_stage = stage_idx < len(stages)

                headers = {"Content-Type": content_type, "Accept": "text/plain"}
                if use_ocr:
                    headers["X-Tika-PDFOcrStrategy"] = "ocr_and_text_extraction"
                    headers["X-Tika-Timeout-Millis"] = str(request_timeout * 1000)

                logger.info(
                    f"🔄 Tika stage {stage_idx}/{len(stages)} for {filename}: "
                    f"{stage_name}, timeout={request_timeout}s, ocr={use_ocr}"
                )

                for attempt in range(self.max_retries):
                    try:
                        self._update_status(
                            processing=True,
                            current_file=filename,
                            progress=30,
                            status=f"processing {stage_name} (attempt {attempt + 1}/{self.max_retries})",
                        )

                        response = requests.put(
                            f"{self.tika_url}/tika",
                            data=file_content,
                            headers=headers,
                            timeout=request_timeout,
                        )
                        if response.status_code != 200:
                            raise requests.RequestException(f"Tika returned status {response.status_code}")

                        text_content = response.text.strip()

                        if (
                            content_type == "application/pdf"
                            and not use_ocr
                            and has_next_stage
                            and len(text_content) < self.pdf_min_text_chars_without_ocr
                        ):
                            logger.info(
                                f"↪️ Non-OCR PDF extraction produced {len(text_content)} chars "
                                f"(threshold {self.pdf_min_text_chars_without_ocr}); escalating to OCR fallback."
                            )
                            break

                        self._update_status(processing=True, current_file=filename, progress=70, status="extracting metadata")
                        metadata = {}
                        try:
                            metadata_headers = {"Content-Type": content_type}
                            metadata_timeout = self.tika_metadata_timeout_ocr if use_ocr else self.tika_metadata_timeout_no_ocr
                            if use_ocr:
                                metadata_headers["X-Tika-Timeout-Millis"] = str(metadata_timeout * 1000)
                            metadata_response = requests.put(
                                f"{self.tika_url}/meta",
                                data=file_content,
                                headers=metadata_headers,
                                timeout=metadata_timeout,
                            )
                            if metadata_response.status_code == 200:
                                metadata = metadata_response.json()
                        except Exception as e:
                            logger.warning(f"⚠️ Could not fetch metadata: {e}")

                        if not text_content or len(text_content) < 10:
                            if use_ocr:
                                text_content = "[No extractable text found. OCR was attempted but content remained minimal.]"
                            else:
                                text_content = f"[No extractable text content found in {Path(filename).suffix} file.]"

                        self._update_status(processing=True, current_file=filename, progress=90, status="finalizing")
                        return {
                            "text": text_content,
                            "metadata": metadata,
                            "status": "success",
                            "filename": filename,
                            "content_type": content_type,
                            "processing_method": "tika",
                            "ocr_used": use_ocr,
                            "tika_stage": stage_name,
                            "tika_timeout_seconds": request_timeout,
                        }

                    except requests.Timeout:
                        logger.warning(
                            f"⚠️ Tika timeout after {request_timeout}s in {stage_name} "
                            f"(attempt {attempt + 1}/{self.max_retries})"
                        )
                    except Exception as e:
                        logger.warning(
                            f"⚠️ Tika stage error in {stage_name}: {e} "
                            f"(attempt {attempt + 1}/{self.max_retries})"
                        )

                    if attempt < self.max_retries - 1:
                        self._update_status(
                            processing=True,
                            current_file=filename,
                            progress=30 + (attempt * 5),
                            status=f"retrying {stage_name} (attempt {attempt + 1}/{self.max_retries})",
                        )
                        time.sleep(self.retry_delay)
                        continue

                if has_next_stage:
                    logger.warning(f"⚠️ Stage {stage_name} failed; trying next stage.")
                    continue

                self._update_status(
                    processing=False,
                    current_file=None,
                    progress=0,
                    status="idle",
                    error=f"Tika processing failed in stage '{stage_name}'",
                )
                return None

            return None

        except Exception as e:
            error_msg = f"Error processing file with Tika: {str(e)}"
            logger.error(f"❌ {error_msg}")
            self._update_status(processing=False, current_file=None, progress=0, status='idle', error=error_msg)
            return None
    
    def _process_text_file(self, file_content: bytes, filename: str) -> Optional[Dict[str, Any]]:
        """Process plain text file"""
        try:
            logger.info(f"🔄 Processing text file: {filename}")
            
            # Try to decode as UTF-8, fallback to latin-1, then replace errors
            try:
                text_content = file_content.decode('utf-8')
            except UnicodeDecodeError:
                text_content = file_content.decode('latin-1')
            
            return {
                'text': text_content.strip(),
                'metadata': {
                    'Content-Type': 'text/plain',
                    'encoding': 'utf-8'
                },
                'status': 'success',
                'filename': filename,
                'processing_method': 'text'
            }
        except Exception as e:
            logger.error(f"❌ Error processing text file: {e}")
            return None
    
    def _process_archive(self, file_content: bytes, filename: str) -> Optional[Dict[str, Any]]:
        """Extract and process archive files"""
        try:
            logger.info(f"🔄 Processing archive: {filename}")
            
            extracted_files = []
            all_text = []
            
            # Determine archive type
            path = Path(filename.lower())
            if path.suffix == '.zip':
                with zipfile.ZipFile(io.BytesIO(file_content)) as zip_ref:
                    for member in zip_ref.namelist():
                        if not member.endswith('/'):  # Skip directories
                            try:
                                content = zip_ref.read(member)
                                extracted_files.append({
                                    'name': member,
                                    'size': len(content)
                                })
                                # Try to extract text if it's a text file
                                if any(member.lower().endswith(ext) for ext in ['.txt', '.md', '.csv', '.json', '.xml']):
                                    try:
                                        text = content.decode('utf-8')
                                        all_text.append(f"=== {member} ===\n{text}\n")
                                    except (UnicodeDecodeError, AttributeError):
                                        # Skip files that can't be decoded as text
                                        pass
                            except Exception as e:
                                logger.warning(f"⚠️ Could not extract {member}: {e}")
            
            elif path.suffix in ['.tar', '.tar.gz', '.tgz']:
                mode = 'r:gz' if path.suffix in ['.tar.gz', '.tgz'] else 'r'
                with tarfile.open(fileobj=io.BytesIO(file_content), mode=mode) as tar_ref:
                    for member in tar_ref.getmembers():
                        if member.isfile():
                            try:
                                fobj = tar_ref.extractfile(member)
                                if fobj is None:
                                    continue
                                content = fobj.read()
                                extracted_files.append({
                                    'name': member.name,
                                    'size': len(content)
                                })
                                # Try to extract text
                                if any(member.name.lower().endswith(ext) for ext in ['.txt', '.md', '.csv', '.json', '.xml']):
                                    try:
                                        text = content.decode('utf-8')
                                        all_text.append(f"=== {member.name} ===\n{text}\n")
                                    except (UnicodeDecodeError, AttributeError):
                                        # Skip files that can't be decoded as text
                                        pass
                            except Exception as e:
                                logger.warning(f"⚠️ Could not extract {member.name}: {e}")
            
            result_text = f"Archive: {filename}\n"
            result_text += f"Extracted {len(extracted_files)} files:\n"
            for f in extracted_files[:20]:  # Limit to first 20 files
                result_text += f"  - {f['name']} ({f['size']} bytes)\n"
            if len(extracted_files) > 20:
                result_text += f"  ... and {len(extracted_files) - 20} more files\n"
            
            if all_text:
                result_text += "\n=== Extracted Text Content ===\n"
                result_text += "\n".join(all_text)
            
            return {
                'text': result_text,
                'metadata': {
                    'archive_type': path.suffix,
                    'files_count': len(extracted_files),
                    'extracted_files': extracted_files[:50]  # Limit metadata
                },
                'status': 'success',
                'filename': filename,
                'processing_method': 'archive'
            }
        except Exception as e:
            logger.error(f"❌ Error processing archive: {e}")
            return None
    
    def process_file(self, file_content: bytes, filename: str) -> Optional[Dict[str, Any]]:
        """Process any file type with appropriate method"""
        file_type, ext = self._get_file_type(filename)
        
        if file_type == 'skip':
            logger.info(f"⏭️  Skipping {filename} (skip extension)")
            return None
        
        if file_type == 'text':
            return self._process_text_file(file_content, filename)
        elif file_type == 'archive':
            return self._process_archive(file_content, filename)
        elif file_type == 'tika':
            return self._process_with_tika(file_content, filename)
        else:
            logger.warning(f"⚠️ Unknown processing method for {filename}")
            return None
    
    @staticmethod
    def output_key_for(object_key: str) -> str:
        """Sibling extract path: same prefix/basename with .txt extension."""
        p = Path(object_key)
        parent = str(p.parent).strip('.')
        return f"{p.stem}.txt" if parent == '' else f"{parent}/{p.stem}.txt"

    @staticmethod
    def _ascii_meta_value(value: str, max_len: int = 200) -> str:
        """URL-encode and hard-cap a single S3 user-metadata value."""
        encoded = quote(str(value or ''), safe='')
        if len(encoded) > max_len:
            return encoded[:max_len]
        return encoded

    @classmethod
    def _metadata_byte_size(cls, metadata: Dict[str, str]) -> int:
        return sum(len(str(k)) + len(str(v)) for k, v in metadata.items())

    def store_processed_content(self, content: str, original_object_key: str,
                                metadata: Dict = None, processing_info: Dict = None,
                                source_etag: Optional[str] = None) -> bool:
        """Store processed content in MinIO with S3-safe (small) user metadata.

        MinIO/S3 rejects PutObject when total user metadata exceeds ~2 KiB
        (MetadataTooLarge). Never embed full Tika metadata in headers.
        """
        try:
            timestamp = int(time.time())
            object_key = self.output_key_for(original_object_key)
            original_filename = Path(original_object_key).name

            # Minimal headers only — ContentType is a PutObject arg, not Metadata.
            s3_metadata = {
                'processed-by': 'universal-processor',
                'original-filename': self._ascii_meta_value(original_filename, 180),
                'processing-timestamp': str(timestamp),
            }
            if source_etag:
                # Strip quotes; keep short for idempotent re-skip.
                s3_metadata['source-etag'] = self._ascii_meta_value(
                    str(source_etag).strip('"'), 64
                )
            if processing_info:
                method = str(processing_info.get('processing_method', 'unknown'))[:40]
                s3_metadata['processing-method'] = method
                if processing_info.get('ocr_used'):
                    s3_metadata['ocr-used'] = 'true'

            # Soft budget before send; drop optional keys if somehow oversized.
            max_meta_bytes = 1800
            while self._metadata_byte_size(s3_metadata) > max_meta_bytes and len(s3_metadata) > 2:
                for drop_key in ('ocr-used', 'processing-method', 'original-filename'):
                    if drop_key in s3_metadata:
                        s3_metadata.pop(drop_key)
                        break
                else:
                    break

            put_kwargs = dict(
                Bucket=self.processed_bucket,
                Key=object_key,
                Body=content.encode('utf-8'),
                ContentType='text/plain; charset=utf-8',
                Metadata=s3_metadata,
            )

            try:
                self.s3_client.put_object(**put_kwargs)
            except ClientError as e:
                error_code = e.response.get('Error', {}).get('Code', 'Unknown')
                if error_code != 'MetadataTooLarge':
                    raise
                # Last-resort: absolute-minimal metadata so extract still lands.
                logger.warning(
                    "⚠️ MetadataTooLarge for %s; retrying with minimal metadata only",
                    object_key,
                )
                put_kwargs['Metadata'] = {
                    'processed-by': 'universal-processor',
                    'processing-timestamp': str(timestamp),
                }
                if source_etag:
                    put_kwargs['Metadata']['source-etag'] = self._ascii_meta_value(
                        str(source_etag).strip('"'), 64
                    )
                self.s3_client.put_object(**put_kwargs)

            logger.info(
                "✅ Stored processed content: %s (%s chars, meta=%sB)",
                object_key,
                len(content),
                self._metadata_byte_size(put_kwargs['Metadata']),
            )
            return True

        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            logger.error(f"❌ Failed to store processed content (S3 error {error_code}): {e}")
            return False
        except Exception as e:
            logger.error(f"❌ Failed to store processed content: {e}")
            return False

    def already_processed(self, object_key: str, source_etag: Optional[str] = None) -> Tuple[bool, str]:
        """Return (skip?, reason) if sibling .txt exists and optionally matches source etag."""
        output_key = self.output_key_for(object_key)
        try:
            head = self.s3_client.head_object(Bucket=self.processed_bucket, Key=output_key)
        except ClientError as e:
            code = e.response.get('Error', {}).get('Code', '')
            if code in ('404', 'NoSuchKey', 'NotFound'):
                return False, 'no_extract'
            # Some gateways use 404 HTTP status without NoSuchKey.
            if e.response.get('ResponseMetadata', {}).get('HTTPStatusCode') == 404:
                return False, 'no_extract'
            logger.warning("⚠️ Error checking extract %s: %s", output_key, e)
            return False, 'check_error'
        except Exception as e:
            logger.warning("⚠️ Error checking if file already processed: %s", e)
            return False, 'check_error'

        meta = {k.lower(): v for k, v in (head.get('Metadata') or {}).items()}
        stored_etag = (meta.get('source-etag') or '').strip('"')
        if source_etag and stored_etag:
            src = str(source_etag).strip('"')
            if stored_etag == src:
                return True, f'sibling_etag_match:{output_key}'
            # Content changed — reprocess.
            return False, f'sibling_etag_mismatch:{output_key}'
        # Extract exists; treat as done (legacy extracts without source-etag).
        return True, f'sibling_exists:{output_key}'

    def process_file_from_minio(self, object_key: str) -> bool:
        """Process a file from MinIO uploads bucket"""
        try:
            filename = Path(object_key).name
            source_etag = None
            try:
                src_head = self.s3_client.head_object(Bucket=self.uploads_bucket, Key=object_key)
                source_etag = src_head.get('ETag')
            except ClientError as e:
                error_code = e.response.get('Error', {}).get('Code', 'Unknown')
                error_msg = f"Failed to head source object (S3 error {error_code}): {e}"
                logger.error("❌ %s", error_msg)
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=error_msg)
                return False

            skip, reason = self.already_processed(object_key, source_etag=source_etag)
            if skip:
                logger.info("⏭️  Skip process reason=%s key=%s", reason, object_key)
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=None)
                return True
            logger.info("🔄 Process reason=%s key=%s", reason, object_key)

            # Update status: file detected, downloading
            self._update_status(processing=True, current_file=filename, progress=5,
                              status='downloading from MinIO', error=None)

            # Download file from uploads bucket
            try:
                response = self.s3_client.get_object(
                    Bucket=self.uploads_bucket,
                    Key=object_key
                )
                file_content = response['Body'].read()
                source_etag = source_etag or response.get('ETag')
            except ClientError as e:
                error_code = e.response.get('Error', {}).get('Code', 'Unknown')
                error_msg = f"Failed to download file from MinIO (S3 error {error_code}): {str(e)}"
                logger.error(f"❌ {error_msg}")
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=error_msg)
                return False
            except Exception as e:
                error_msg = f"Failed to download file from MinIO: {str(e)}"
                logger.error(f"❌ {error_msg}")
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=error_msg)
                return False

            # Process file
            result = self.process_file(file_content, filename)

            if not result or result['status'] != 'success':
                logger.error(f"❌ Processing failed for {filename}")
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=f"Processing failed: {filename}")
                return False

            # Update status: storing result
            self._update_status(processing=True, current_file=filename, progress=95,
                              status='storing processed content', error=None)

            # Store processed content (no bulky Tika metadata in S3 headers)
            success = self.store_processed_content(
                content=result['text'],
                original_object_key=object_key,
                metadata=None,
                processing_info=result,
                source_etag=source_etag,
            )

            if success:
                logger.info(f"✅ Successfully processed: {filename}")
                logger.info(f"📄 Text length: {len(result['text'])} characters")
                logger.info(f"🔧 Method: {result.get('processing_method', 'unknown')}")

                # Update status: complete (clear sticky error so UI stops alerting)
                self._update_status(processing=False, current_file=None, progress=100,
                                  status='completed', error=None)
                return True
            else:
                logger.error(f"❌ Failed to store processed content")
                self._update_status(processing=False, current_file=None, progress=0,
                                  status='idle', error=f"Failed to store: {filename}")
                return False

        except Exception as e:
            logger.error(f"❌ Error processing file from MinIO: {e}")
            self._update_status(processing=False, current_file=None, progress=0,
                              status='idle', error=str(e))
            return False
    
    def get_processing_stats(self) -> Dict[str, Any]:
        """Get statistics about processed files"""
        try:
            stats = {
                'total_processed': 0,
                'by_type': {},
                'by_method': {},
                'total_size': 0
            }
            
            # List all processed files
            continuation_token = None
            while True:
                kwargs = {'Bucket': self.processed_bucket}
                if continuation_token:
                    kwargs['ContinuationToken'] = continuation_token
                
                response = self.s3_client.list_objects_v2(**kwargs)
                for obj in response.get('Contents', []):
                    if obj['Key'].lower().endswith('.txt'):
                        stats['total_processed'] += 1
                        stats['total_size'] += obj['Size']
                        
                        # Try to get metadata
                        try:
                            meta_response = self.s3_client.head_object(
                                Bucket=self.processed_bucket,
                                Key=obj['Key']
                            )
                            metadata = meta_response.get('Metadata', {})
                            method = metadata.get('processing-method', 'unknown')
                            stats['by_method'][method] = stats['by_method'].get(method, 0) + 1
                        except (KeyError, TypeError, AttributeError):
                            # Metadata key doesn't exist or wrong type, skip
                            pass
                
                if response.get('IsTruncated'):
                    continuation_token = response.get('NextContinuationToken')
                else:
                    break
            
            return stats
            
        except Exception as e:
            logger.error(f"❌ Failed to get stats: {e}")
            return {}
