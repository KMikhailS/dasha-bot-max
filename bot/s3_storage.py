import logging
import os

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "")
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_ENDPOINT = os.getenv("S3_ENDPOINT", "https://storage.yandexcloud.net")

_client = None

# Коды ошибок S3, при которых имеет смысл повторить запрос
_RETRYABLE_CODES = {"SlowDown", "RequestTimeout", "ServiceUnavailable", "InternalError"}


def is_configured() -> bool:
    """Проверить, что все обязательные переменные S3 заданы."""
    return bool(S3_ACCESS_KEY and S3_SECRET_KEY and S3_BUCKET)


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client(
            "s3",
            endpoint_url=S3_ENDPOINT,
            aws_access_key_id=S3_ACCESS_KEY,
            aws_secret_access_key=S3_SECRET_KEY,
        )
    return _client


def _is_retryable(exc: ClientError) -> bool:
    code = exc.response.get("Error", {}).get("Code", "")
    return code in _RETRYABLE_CODES


def upload_text(
    user_id: int,
    record_id: str,
    text: str,
    suffix: str = "transcription",
    title: str | None = None,
) -> str:
    """Загрузить текст в S3. Возвращает s3_key."""
    key = f"users/{user_id}/records/{record_id}/{suffix}.txt"
    filename = f"{title or suffix}.txt"
    metadata = {"user-id": str(user_id), "record-id": record_id}

    extra_args: dict = {
        "Bucket": S3_BUCKET,
        "Key": key,
        "Body": text.encode("utf-8"),
        "ContentType": "text/plain; charset=utf-8",
        "ContentDisposition": f'attachment; filename="{filename}"',
        "Metadata": metadata,
    }

    try:
        _get_client().put_object(**extra_args)
        logger.info("Загружен текст в S3: %s", key)
        return key
    except ClientError as exc:
        if _is_retryable(exc):
            logger.warning("Transient S3 ошибка, повторяю: %s", exc)
            _get_client().put_object(**extra_args)
            logger.info("Повторная загрузка в S3 успешна: %s", key)
            return key
        logger.error("Ошибка загрузки в S3: %s", exc)
        raise


def download_text(s3_key: str) -> str:
    """Скачать текст из S3."""
    try:
        response = _get_client().get_object(Bucket=S3_BUCKET, Key=s3_key)
        return response["Body"].read().decode("utf-8")
    except ClientError as exc:
        logger.error("Ошибка скачивания из S3: %s", exc)
        raise


def delete_object(s3_key: str) -> None:
    """Удалить объект из S3."""
    try:
        _get_client().delete_object(Bucket=S3_BUCKET, Key=s3_key)
        logger.info("Удалён объект из S3: %s", s3_key)
    except ClientError as exc:
        logger.error("Ошибка удаления из S3: %s", exc)


def get_presigned_url(s3_key: str, expires_in: int = 3600) -> str | None:
    """Сгенерировать presigned URL для скачивания объекта из S3.

    Args:
        s3_key: ключ объекта в S3.
        expires_in: время жизни ссылки в секундах (по умолчанию 1 час).

    Returns:
        URL или None при ошибке.
    """
    try:
        url = _get_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": S3_BUCKET, "Key": s3_key},
            ExpiresIn=expires_in,
        )
        logger.info("Сгенерирован presigned URL для %s (ttl=%ds)", s3_key, expires_in)
        return url
    except ClientError as exc:
        logger.error("Ошибка генерации presigned URL: %s", exc)
        return None
