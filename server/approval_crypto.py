"""Public keys and signatures supplied by registered mobile devices."""
import base64
import binascii

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def load_key(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 256:
        raise ValueError("유효한 기기 공개키가 필요합니다.")
    try:
        key = serialization.load_der_public_key(base64.b64decode(encoded, validate=True))
    except (ValueError, TypeError, UnsupportedAlgorithm, binascii.Error) as exc:
        raise ValueError("기기 공개키를 읽을 수 없습니다.") from exc
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("기기의 P-256 공개키가 필요합니다.")
    return key


def verify_signature(public_key, challenge, signature):
    if not isinstance(challenge, str) or not isinstance(signature, str) or len(signature) > 160:
        return False
    try:
        load_key(public_key).verify(base64.b64decode(signature, validate=True),
                                    challenge.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError, binascii.Error):
        return False
