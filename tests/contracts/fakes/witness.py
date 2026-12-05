"""Witness slot placeholder. S13.3 replaces it. Until then exports refuse."""


class WitnessUnavailable(Exception):
    failure_class = "WITNESS_UNAVAILABLE"


def witness_sign(ns, payload_bytes):
    raise WitnessUnavailable("WITNESS_UNAVAILABLE")


def witness_verify(ns, payload_bytes, sig, key_id) -> bool:
    raise WitnessUnavailable("WITNESS_UNAVAILABLE")
