"""deepwork.stop contract fake. S5.2 implements it; S6.2 codes against this signature."""


def stop(job_id, reason):
    return {"state": "stopped", "draft_ref": None, "checkpoint_id": None, "job_id": job_id, "reason_code": reason}
