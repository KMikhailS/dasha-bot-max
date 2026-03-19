"""Отправка сообщений с изображениями (MAX). Кэширует upload-токены после первой отправки."""

import logging
import os

from maxapi import Bot
from maxapi.enums.upload_type import UploadType
from maxapi.types.attachments.upload import AttachmentPayload, AttachmentUpload
from maxapi.types.input_media import InputMedia

logger = logging.getLogger(__name__)

IMAGES_DIR = os.path.join(os.path.dirname(__file__), "..", "images")

IMAGE_FILES = {
    "logo": "dasha-main-logo.png",
    "voice_message": "dasha-voice-message.jpg",
    "send_file": "dasha-send-file.jpg",
    "invite_friend": "dasha-invite-friend.jpg",
    "faq": "dasha-faq.jpg",
    "my_notes": "dasha-my-notes.jpg",
    "payments": "dasha-payments.jpg",
    "time_limit": "dasha-time-limit.jpg",
    "error": "dasha_error.jpg",
}

# Кэш upload-токенов по имени изображения
_cached_tokens: dict[str, str] = {}


def _get_image_path(image_name: str) -> str | None:
    """Получить путь к файлу изображения."""
    filename = IMAGE_FILES.get(image_name)
    if not filename:
        return None
    path = os.path.join(IMAGES_DIR, filename)
    return path if os.path.exists(path) else None


def _get_photo_attachment(image_name: str = "logo"):
    """Вернуть AttachmentUpload из кэша или InputMedia для первой загрузки."""
    cached = _cached_tokens.get(image_name)
    if cached:
        return AttachmentUpload(
            type=UploadType.IMAGE,
            payload=AttachmentPayload(token=cached),
        )
    path = _get_image_path(image_name)
    if path:
        return InputMedia(path=path)
    return None


def _cache_token_from_response(image_name: str, result) -> None:
    """Извлечь upload-токен из ответа и сохранить в кэш."""
    if image_name in _cached_tokens:
        return
    try:
        msg = result.message
        if msg and msg.body and msg.body.attachments:
            for att in msg.body.attachments:
                if hasattr(att, "payload") and hasattr(att.payload, "token"):
                    token = att.payload.token
                    if token:
                        _cached_tokens[image_name] = token
                        return
    except Exception:
        pass


async def send_logo(
    bot: Bot,
    chat_id: int,
    text: str,
    attachments: list | None = None,
    parse_mode=None,
    image: str = "logo",
):
    """Отправить сообщение с изображением + кнопками."""
    all_attachments = []

    photo = _get_photo_attachment(image)
    if photo and len(text) <= 4000:
        all_attachments.append(photo)

    if attachments:
        all_attachments.extend(attachments)

    result = await bot.send_message(
        chat_id=chat_id,
        text=text,
        attachments=all_attachments or None,
        parse_mode=parse_mode,
    )

    if result and photo:
        _cache_token_from_response(image, result)

    return result


async def edit_or_send_logo(
    bot: Bot,
    chat_id: int,
    message_id: str | None,
    text: str,
    attachments: list | None = None,
    parse_mode=None,
    image: str = "logo",
) -> None:
    """Удалить старое сообщение и отправить новое с изображением."""
    if message_id:
        try:
            await bot.delete_message(message_id=message_id)
        except Exception:
            pass
    try:
        await send_logo(bot, chat_id, text, attachments=attachments,
                        parse_mode=parse_mode, image=image)
    except Exception:
        try:
            await bot.send_message(chat_id=chat_id, text=text,
                                   attachments=attachments or None,
                                   parse_mode=parse_mode)
        except Exception:
            pass
