from passlib.hash import pbkdf2_sha256


def hash_password(password: str) -> str:
    """
    Надёжный хэш без bcrypt (чтобы не было лимита 72 байта и проблем с backend).
    """
    return pbkdf2_sha256.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return pbkdf2_sha256.verify(password, password_hash)

