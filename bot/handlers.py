import asyncio
import logging
import os
import tempfile
import uuid

import aiohttp
from maxapi import Bot, Router
from maxapi.enums.attachment import AttachmentType
from maxapi.filters.command import Command
from maxapi.types.updates import BotStarted, MessageCallback, MessageCreated

from bot.audio_splitter import extract_audio
from bot.callbacks import dispatch_callback
from bot.config import MAX_BOT_LINK, MAX_BOT_TOKEN, SUPPORTED_AUDIO_EXTENSIONS
from bot.keyboards import (
    ONBOARDING_MESSAGES,
    back_to_menu_kb,
    callback_button,
    help_kb,
    inline_keyboard,
    main_menu_kb,
    onboarding_kb,
    plans_kb,
    post_transcription_kb,
    records_list_kb,
    settings_kb,
)
from bot.link_downloader import download_audio_from_url, extract_media_url
from bot.logo import send_logo
from bot.report_generator import answer_question
from bot.s3_storage import is_configured as s3_is_configured, upload_text
from bot.states import fsm, UserState
from bot.transcriber import TranscriptionError, transcribe_audio

from bot.database import (
    add_referral,
    deduct_balance,
    find_user_by_ref_code,
    get_or_create_user,
    get_record,
    get_referral_count,
    get_referral_minutes_earned,
    get_user_balance,
    get_user_plan_info,
    get_user_records,
    get_user_ref_code,
    get_user_settings,
    is_user_onboarded,
    rename_record,
    save_record,
)

logger = logging.getLogger(__name__)

bot = Bot(token=MAX_BOT_TOKEN)
router = Router()

WELCOME_TEXT = (
    "👋 Привет! Я Даша.\n\n"
    "Говори — я запишу.\n\n"
    "Обрабатываю:\n"
    "🎵 Аудио и видео файлы\n"
    "🔗 Ссылки YouTube, VK, Instagram\n"
    "💬 Голосовые сообщения\n\n"
    "Выбери, что хочешь сделать:"
)


@router.bot_started()
async def cmd_start(event: BotStarted) -> None:
    user = event.user
    _register_user(user)
    user_id = user.user_id
    chat_id = event.chat_id

    # Обработка реферальной ссылки (deep link payload)
    if user_id and event.payload:
        payload = event.payload
        if payload.startswith("ref_"):
            ref_code = payload[4:]
            referrer_id = find_user_by_ref_code(ref_code)
            if referrer_id and referrer_id != user_id:
                if add_referral(referrer_id, user_id):
                    await bot.send_message(
                        chat_id=chat_id,
                        text="🎉 Реферальный бонус активирован! Тебе и другу по +60 минут.",
                    )

    if user_id and not is_user_onboarded(user_id):
        await send_logo(
            bot, chat_id,
            text=ONBOARDING_MESSAGES[1],
            attachments=[onboarding_kb(1)],
        )
    else:
        await _send_welcome(chat_id)


@router.message_created(Command("start"))
async def cmd_start_text(event: MessageCreated) -> None:
    user = event.message.sender
    if user:
        _register_user(user)
    chat_id = event.message.recipient.chat_id
    user_id = user.user_id if user else 0
    if user_id and not is_user_onboarded(user_id):
        await send_logo(
            bot, chat_id,
            text=ONBOARDING_MESSAGES[1],
            attachments=[onboarding_kb(1)],
        )
    else:
        await _send_welcome(chat_id)


@router.message_created(Command("record"))
async def cmd_record(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    await send_logo(
        bot, chat_id,
        "🎤 Готова слушать! Запиши голосовое сообщение — я сразу его расшифрую ✨",
        attachments=[back_to_menu_kb()],
        image="voice_message",
    )


@router.message_created(Command("upload"))
async def cmd_upload(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    await send_logo(
        bot, chat_id,
        "📤 Отправь мне файл или ссылку — я приму почти всё!\n\n"
        "🎵 Аудио: MP3, WAV, OGG, FLAC, M4A\n"
        "🎬 Видео: MP4, AVI, MOV, MKV, WebM\n"
        "🔗 Ссылки: YouTube, TikTok, VK, Instagram и другие",
        attachments=[back_to_menu_kb()],
        image="send_file",
    )


@router.message_created(Command("records"))
async def cmd_records(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    user_id = event.message.sender.user_id if event.message.sender else 0
    records = get_user_records(user_id, limit=100)
    if not records:
        kb = inline_keyboard([
            [callback_button("🎤 Записать аудио", "scenario:record")],
            [callback_button("🔙 Главное меню", "menu:main")],
        ])
        await send_logo(
            bot, chat_id,
            "📁 Здесь пока пусто. Запиши первое аудио — и оно появится тут!",
            attachments=[kb],
            image="my_notes",
        )
    else:
        await send_logo(
            bot, chat_id,
            f"📁 Твои записи ({len(records)} шт.):",
            attachments=[records_list_kb(records, page=0)],
            image="my_notes",
        )


@router.message_created(Command("plan"))
async def cmd_plan(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    user_id = event.message.sender.user_id if event.message.sender else 0
    balance = get_user_balance(user_id)
    balance_str = "безлимит" if balance == -1 else f"{balance} мин"
    await send_logo(
        bot, chat_id,
        f"⏱ Твой баланс: {balance_str}\n\n"
        "⭐ Выбери тариф, который подходит именно тебе:",
        attachments=[plans_kb()],
        image="payments",
    )


@router.message_created(Command("balance"))
async def cmd_balance(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    user_id = event.message.sender.user_id if event.message.sender else 0
    plan_info = get_user_plan_info(user_id)
    balance = plan_info["balance"]
    balance_str = "безлимит" if balance == -1 else f"{balance} мин"
    await send_logo(
        bot, chat_id,
        f"📋 Тариф: {plan_info['name']}\n⏱ Остаток: {balance_str}",
        attachments=[back_to_menu_kb()],
    )


@router.message_created(Command("invite"))
async def cmd_invite(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    user_id = event.message.sender.user_id if event.message.sender else 0
    ref_code = get_user_ref_code(user_id)
    count = get_referral_count(user_id)
    earned = get_referral_minutes_earned(user_id)
    ref_link = f"{MAX_BOT_LINK}?start=ref_{ref_code}"

    await send_logo(
        bot, chat_id,
        f"💌 Пригласи друга!\n\n"
        f"Поделись ссылкой — и вы оба получите по +60 минут бесплатно.\n\n"
        f"🔗 Твоя ссылка: {ref_link}\n\n"
        f"👥 Приглашено: {count}\n"
        f"⏱ Заработано минут: {earned}",
        attachments=[back_to_menu_kb()],
        image="invite_friend",
    )


@router.message_created(Command("help"))
async def cmd_help(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    await send_logo(
        bot, chat_id,
        "❓ Чем могу помочь?",
        attachments=[help_kb()],
        image="faq",
    )


@router.message_created(Command("settings"))
async def cmd_settings(event: MessageCreated) -> None:
    chat_id = event.message.recipient.chat_id
    user_id = event.message.sender.user_id if event.message.sender else 0
    s = get_user_settings(user_id)
    await send_logo(
        bot, chat_id,
        "⚙️ Настройки:",
        attachments=[settings_kb(s)],
    )


@router.message_callback()
async def on_callback(event: MessageCallback) -> None:
    payload = event.callback.payload or ""
    user_id = event.callback.user.user_id
    chat_id = event.message.recipient.chat_id if event.message else None
    message_id = event.message.body.mid if event.message and event.message.body else None

    if not chat_id:
        logger.warning("Callback без chat_id: %s", payload)
        return

    logger.info("Callback от user=%s: %s", user_id, payload)

    handled = await dispatch_callback(bot, chat_id, message_id, user_id, payload)
    if handled:
        return

    # Неизвестный callback
    await bot.send_message(
        chat_id=chat_id,
        text="⚙️ Эта функция пока в разработке.",
        attachments=[back_to_menu_kb()],
    )


DOWNLOADING_TEXT = "⏳ Скачиваю аудио…"
PREPARING_TEXT = "⏳ Подготавливаю аудио…"

INVALID_FILE_TEXT = (
    "❌ Отправь аудиофайл, голосовое, видеосообщение "
    "или ссылку на YouTube / Instagram / VK / Одноклассники видео.\n\n"
    "Поддерживаемые форматы: MP3, MP4, M4A, WAV, WebM, OGG.\n"
    "Ссылки: YouTube, Instagram, VK, Одноклассники."
)


@router.message_created()
async def on_message(event: MessageCreated) -> None:
    """Обработка входящих сообщений: медиа-вложения, ссылки, FSM-состояния."""
    message = event.message
    chat_id = message.recipient.chat_id
    user_id = message.sender.user_id if message.sender else 0

    # Пропускаем команды — они обрабатываются отдельными хендлерами
    text = message.body.text if message.body else None
    if text and text.startswith("/"):
        return

    # Проверяем наличие медиа-вложений
    attachments = message.body.attachments if message.body else None
    if attachments:
        for attachment in attachments:
            if attachment.type in (
                AttachmentType.AUDIO,
                AttachmentType.VIDEO,
                AttachmentType.FILE,
            ):
                await _handle_media_attachment(chat_id, user_id, attachment)
                return

    # Текстовое сообщение — проверяем FSM-состояния
    state = fsm.get_state(user_id)

    if state == UserState.WAITING_FOR_TITLE:
        await _handle_rename(chat_id, user_id, text)
        return

    if state == UserState.WAITING_FOR_QUESTION:
        await _handle_qa_question(chat_id, user_id, text)
        return

    # Проверяем URL (YouTube, VK, Instagram и т.д.)
    if text:
        url = extract_media_url(text)
        if url:
            await _handle_url(chat_id, user_id, url)
            return

    # Неизвестное сообщение
    await send_logo(bot, chat_id, INVALID_FILE_TEXT, attachments=[back_to_menu_kb()])


async def _handle_media_attachment(
    chat_id: int, user_id: int, attachment,
) -> None:
    """Скачать файл из вложения, транскрибировать, сохранить."""
    # Определяем URL и имя файла
    is_video = False

    if attachment.type == AttachmentType.AUDIO:
        download_url = attachment.payload.url if attachment.payload else None
        filename = "audio.ogg"
    elif attachment.type == AttachmentType.VIDEO:
        is_video = True
        download_url = None
        if attachment.urls:
            download_url = (
                attachment.urls.mp4_720
                or attachment.urls.mp4_480
                or attachment.urls.mp4_360
                or attachment.urls.mp4_240
            )
        filename = "video.mp4"
    elif attachment.type == AttachmentType.FILE:
        download_url = attachment.payload.url if attachment.payload else None
        filename = getattr(attachment, "filename", None) or "file"
        ext = os.path.splitext(filename)[1].lower()
        if ext not in SUPPORTED_AUDIO_EXTENSIONS:
            await bot.send_message(chat_id=chat_id, text=INVALID_FILE_TEXT)
            return
    else:
        return

    if not download_url:
        await bot.send_message(
            chat_id=chat_id,
            text="❌ Не удалось получить ссылку на файл.",
        )
        return

    status_result = await bot.send_message(chat_id=chat_id, text=DOWNLOADING_TEXT)
    status_mid = None
    if status_result and status_result.message and status_result.message.body:
        status_mid = status_result.message.body.mid

    tmp_dir = tempfile.mkdtemp(prefix="transcriber_")

    try:
        dest_path = os.path.join(tmp_dir, filename)
        async with aiohttp.ClientSession() as session:
            async with session.get(download_url) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                with open(dest_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(64 * 1024):
                        f.write(chunk)

        logger.info("Скачан файл: %s", dest_path)

        if is_video:
            dest_path = await extract_audio(dest_path)
            logger.info("Аудио извлечено из видео: %s", dest_path)

        await _process_audio(chat_id, user_id, dest_path, status_mid)

    except TranscriptionError as exc:
        logger.error("Ошибка транскрибации: %s", exc)
        await bot.send_message(chat_id=chat_id, text=f"❌ {exc}")

    except Exception as exc:
        logger.exception("Непредвиденная ошибка: %s", exc)
        await bot.send_message(
            chat_id=chat_id, text="❌ Произошла ошибка при обработке файла.",
        )

    finally:
        _cleanup_tmp(tmp_dir)


async def _handle_url(chat_id: int, user_id: int, url: str) -> None:
    """Скачать аудио по ссылке (YouTube и т.д.) и транскрибировать."""
    status_result = await bot.send_message(
        chat_id=chat_id, text="⏳ Скачиваю аудио по ссылке…",
    )
    status_mid = None
    if status_result and status_result.message and status_result.message.body:
        status_mid = status_result.message.body.mid

    tmp_dir = tempfile.mkdtemp(prefix="transcriber_url_")

    try:
        audio_path = await asyncio.to_thread(download_audio_from_url, url, tmp_dir)
        logger.info("Аудио скачано из URL: %s → %s", url, audio_path)

        await _process_audio(chat_id, user_id, audio_path, status_mid)

    except RuntimeError as exc:
        logger.error("Ошибка скачивания по ссылке: %s", exc)
        await bot.send_message(chat_id=chat_id, text=f"❌ {exc}")

    except TranscriptionError as exc:
        logger.error("Ошибка транскрибации: %s", exc)
        await bot.send_message(chat_id=chat_id, text=f"❌ {exc}")

    except Exception as exc:
        logger.exception("Непредвиденная ошибка: %s", exc)
        await bot.send_message(
            chat_id=chat_id, text="❌ Произошла ошибка при обработке ссылки.",
        )

    finally:
        _cleanup_tmp(tmp_dir)


async def _process_audio(
    chat_id: int,
    user_id: int,
    audio_path: str,
    status_mid: str | None,
) -> None:
    """Транскрибировать аудиофайл, сохранить запись, отправить результат."""

    async def _update_status(text: str) -> None:
        if status_mid:
            try:
                await bot.edit_message(message_id=status_mid, text=text)
            except Exception:
                pass

    def _report_progress(current: int, total: int) -> None:
        pct = current * 100 // total
        asyncio.ensure_future(_update_status(f"⏳ Транскрибирую аудио… {pct}%"))

    await _update_status(PREPARING_TEXT)

    text = await transcribe_audio(audio_path, _report_progress)

    if not text.strip():
        await bot.send_message(
            chat_id=chat_id, text="⚠️ Не удалось распознать речь в аудио.",
        )
        return

    await _update_status("⏳ Сохраняю результат…")

    # Сохраняем запись в БД
    record_id = uuid.uuid4().hex[:16]
    audio_stem = os.path.splitext(os.path.basename(audio_path))[0]
    title = audio_stem[:100] or "Запись"

    # Сохраняем текст в S3
    s3_key = None
    if s3_is_configured():
        try:
            s3_key = upload_text(user_id, record_id, text, title=title)
        except Exception as exc:
            logger.warning("Не удалось загрузить текст в S3: %s", exc)
    else:
        logger.debug("S3 не настроен, текст будет сохранён только в БД")

    try:
        save_record(
            record_id=record_id,
            user_id=user_id,
            title=title,
            transcription_text=text if not s3_key else None,
            text_s3_key=s3_key,
        )
    except Exception as exc:
        logger.error("Ошибка сохранения записи: %s", exc)

    await _update_status("✅ Транскрибация завершена!")

    # Отправляем текст
    kb = post_transcription_kb(record_id)
    if len(text) < 4000:
        await bot.send_message(chat_id=chat_id, text=text, attachments=[kb])
    else:
        # Длинный текст — отправляем файлом + обрезанный превью
        import tempfile as _tf
        tmp_dir = _tf.mkdtemp(prefix="result_")
        txt_path = os.path.join(tmp_dir, f"{title}.txt")
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text)

        from maxapi.types.input_media import InputMedia
        await bot.send_message(
            chat_id=chat_id,
            text=f"📄 {title}",
            attachments=[InputMedia(path=txt_path), kb],
        )

        try:
            os.remove(txt_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass

    logger.info("Транскрипция отправлена в чат %s", chat_id)


async def _handle_rename(chat_id: int, user_id: int, text: str | None) -> None:
    """Обработка нового названия записи (FSM: WAITING_FOR_TITLE)."""
    data = fsm.get_data(user_id)
    record_id = data.get("rename_record_id")
    fsm.clear(user_id)

    if not text or not text.strip():
        await bot.send_message(
            chat_id=chat_id,
            text="⚠️ Название не может быть пустым.",
            attachments=[back_to_menu_kb()],
        )
        return

    if not record_id:
        await bot.send_message(
            chat_id=chat_id,
            text="⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
        )
        return

    new_title = text.strip()[:100]
    try:
        rename_record(record_id, new_title)
    except Exception as exc:
        logger.error("Ошибка переименования записи %s: %s", record_id, exc)
        await bot.send_message(
            chat_id=chat_id, text="❌ Не удалось переименовать запись.",
        )
        return

    from bot.keyboards import record_card_kb
    await bot.send_message(
        chat_id=chat_id,
        text=f"✅ Запись переименована: «{new_title}»",
        attachments=[record_card_kb(record_id)],
    )


async def _handle_qa_question(chat_id: int, user_id: int, text: str | None) -> None:
    """Обработка вопроса по тексту записи (FSM: WAITING_FOR_QUESTION)."""
    data = fsm.get_data(user_id)
    record_id = data.get("qa_record_id")

    if not text or not text.strip():
        await bot.send_message(chat_id=chat_id, text="⚠️ Напиши вопрос текстом.")
        return

    if not record_id:
        fsm.clear(user_id)
        await bot.send_message(
            chat_id=chat_id,
            text="⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
        )
        return

    record = get_record(record_id)
    if not record:
        fsm.clear(user_id)
        await bot.send_message(
            chat_id=chat_id,
            text="⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
        )
        return

    # Загружаем транскрипцию
    from bot.s3_storage import download_text
    s3_key = record.get("text_s3_key")
    if s3_key:
        transcription = await asyncio.to_thread(download_text, s3_key)
    else:
        transcription = record.get("transcription_text") or ""

    if not transcription.strip():
        await bot.send_message(chat_id=chat_id, text="⚠️ Текст записи пуст.")
        return

    status_result = await bot.send_message(chat_id=chat_id, text="⏳ Думаю над ответом…")
    status_mid = None
    if status_result and status_result.message and status_result.message.body:
        status_mid = status_result.message.body.mid

    answer = await asyncio.to_thread(answer_question, transcription, text.strip())

    if status_mid:
        try:
            await bot.delete_message(message_id=status_mid)
        except Exception:
            pass

    if not answer:
        await bot.send_message(
            chat_id=chat_id, text="❌ Не удалось найти ответ в тексте записи.",
        )
        return

    kb = inline_keyboard([
        [callback_button("🔙 Назад к действиям", f"questions:back:{record_id}")],
    ])
    await bot.send_message(
        chat_id=chat_id,
        text=answer,
        attachments=[kb],
    )


def _cleanup_tmp(tmp_dir: str) -> None:
    """Удалить временную директорию со всеми файлами."""
    import shutil
    try:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        pass


async def _send_welcome(chat_id: int) -> None:
    await send_logo(
        bot, chat_id,
        text=WELCOME_TEXT,
        attachments=[main_menu_kb()],
    )


def _register_user(user: object) -> None:
    if not user:
        return
    user_id = getattr(user, "user_id", None)
    if not user_id:
        return
    username = getattr(user, "username", None)
    first_name = getattr(user, "name", None)
    try:
        get_or_create_user(user_id, username, first_name)
    except Exception as exc:
        logger.error("Ошибка регистрации пользователя %s: %s", user_id, exc)
