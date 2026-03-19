"""Маршрутизация callback-запросов по префиксам (MAX)."""

import asyncio
import logging
import threading
import time

from maxapi import Bot
from maxapi.types.input_media import InputMedia

from bot.config import MAX_BOT_LINK
from bot.states import fsm, UserState

from bot.database import (
    PLANS,
    delete_record,
    get_record,
    get_referral_count,
    get_referral_minutes_earned,
    get_user_balance,
    get_user_plan_info,
    get_user_records,
    get_user_ref_code,
    get_user_settings,
    mark_payment_paid,
    save_payment,
    set_user_onboarded,
    update_user_setting,
)
from bot.keyboards import (
    ONBOARDING_MESSAGES,
    back_to_menu_kb,
    callback_button,
    delete_confirm_kb,
    help_kb,
    inline_keyboard,
    link_button,
    main_menu_kb,
    onboarding_kb,
    plans_kb,
    post_transcription_kb,
    record_card_kb,
    records_list_kb,
    reports_submenu_kb,
    settings_kb,
)
from bot.logo import edit_or_send_logo, send_logo
from bot.payment import create_payment, get_payment_status
from bot.report_generator import generate_report
from bot.s3_storage import delete_object, download_text, get_presigned_url

logger = logging.getLogger(__name__)

MAIN_MENU_TEXT = (
    "👋 Привет! Я Даша.\n\n"
    "Говори — я запишу.\n\n"
    "Обрабатываю:\n"
    "🎵 Аудио и видео файлы\n"
    "🔗 Ссылки YouTube, VK, Instagram\n"
    "💬 Голосовые сообщения\n\n"
    "Выбери, что хочешь сделать:"
)

HELP_FAQ = {
    "record": (
        "🤔 <b>Как записать аудио?</b>\n\n"
        "1. Нажми «🎤 Записать аудио» в главном меню\n"
        "2. Запиши голосовое сообщение\n"
        "3. Я расшифрую его за несколько секунд!"
    ),
    "formats": (
        "📎 <b>Поддерживаемые форматы</b>\n\n"
        "🎵 Аудио: MP3, WAV, OGG, FLAC, M4A, AAC, WMA, OPUS\n"
        "🎬 Видео: MP4, AVI, MOV, MKV, WebM, 3GP\n"
        "🔗 Ссылки: YouTube, TikTok, VK Video, Vimeo, Rutube, ОК, Twitch, Twitter/X, Instagram Reels"
    ),
    "youtube": (
        "🌐 <b>Как загрузить с YouTube?</b>\n\n"
        "Просто отправь мне ссылку на видео — я сама скачаю аудио и расшифрую.\n"
        "Работает с YouTube, VK, Instagram и другими платформами."
    ),
    "payment": (
        "💳 <b>Как оплатить?</b>\n\n"
        "Нажми «⭐ Тарифы» в главном меню и выбери подходящий план.\n"
        "Оплата через ЮKassa (карты, СБП)."
    ),
    "support": (
        "👤 <b>Поддержка</b>\n\n"
        "Если у тебя вопрос или проблема — напиши @dasha_support."
    ),
}


async def dispatch_callback(
    bot: Bot,
    chat_id: int,
    message_id: str | None,
    user_id: int,
    payload: str,
) -> bool:
    """Обработать callback по префиксу. Возвращает True если обработан."""

    if payload == "menu:main":
        await _show_main_menu(bot, chat_id, message_id)
        return True

    if payload.startswith("onboarding:"):
        await _handle_onboarding(bot, chat_id, message_id, user_id, payload)
        return True

    if payload.startswith("scenario:"):
        await _handle_scenario(bot, chat_id, message_id, user_id, payload)
        return True

    if payload.startswith("record:"):
        await _handle_record(bot, chat_id, message_id, user_id, payload)
        return True

    if payload.startswith("records:page:"):
        page = int(payload.split(":", 2)[2])
        records = get_user_records(user_id, limit=100)
        count = len(records)
        await edit_or_send_logo(
            bot, chat_id, message_id,
            f"📁 Твои записи ({count} шт.):",
            attachments=[records_list_kb(records, page=page)],
            image="my_notes",
        )
        return True

    if payload.startswith("summary:gen:"):
        record_id = payload.split(":", 2)[2]
        await _handle_report(bot, chat_id, message_id, "summary", record_id)
        return True

    if payload.startswith("summary:back:"):
        record_id = payload.split(":", 2)[2]
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "✅ Что сделать с текстом?",
            attachments=[post_transcription_kb(record_id)],
        )
        return True

    if payload.startswith("questions:gen:"):
        record_id = payload.split(":", 2)[2]
        await _start_qa_mode(bot, chat_id, message_id, user_id, record_id)
        return True

    if payload.startswith("questions:back:"):
        record_id = payload.split(":", 2)[2]
        fsm.clear(user_id)
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "✅ Что сделать с текстом?",
            attachments=[post_transcription_kb(record_id)],
        )
        return True

    if payload.startswith("report:"):
        parts = payload.split(":", 2)
        if len(parts) == 3:
            report_type, record_id = parts[1], parts[2]
            await _handle_report(bot, chat_id, message_id, report_type, record_id)
            return True

    if payload.startswith("reports:menu:"):
        record_id = payload.split(":", 2)[2]
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "📊 Дополнительные отчёты:",
            attachments=[reports_submenu_kb(record_id)],
        )
        return True

    if payload.startswith("help:faq:"):
        topic = payload.split(":", 2)[2]
        text = HELP_FAQ.get(topic, "Раздел не найден.")
        kb = inline_keyboard([
            [callback_button("🔙 Назад к вопросам", "scenario:help")],
        ])
        await edit_or_send_logo(
            bot, chat_id, message_id, text,
            attachments=[kb], parse_mode="HTML", image="faq",
        )
        return True

    if payload.startswith("settings:"):
        await _handle_settings(bot, chat_id, message_id, user_id, payload)
        return True

    if payload.startswith("plan:"):
        await _handle_plan(bot, chat_id, message_id, user_id, payload)
        return True

    if payload.startswith("referral:"):
        await _show_referral(bot, chat_id, message_id, user_id)
        return True

    return False


_REPORT_LABELS = {
    "summary": "✨ Краткий конспект",
    "insights": "💡 Ключевые инсайты",
    "action_items": "✅ Список задач",
    "questions": "❓ Вопросы к тексту",
    "mind_map": "🧠 Mind Map",
    "swot": "📈 SWOT-анализ",
    "timeline": "🕒 Timeline",
    "quotes": "🗣️ Цитаты спикеров",
    "decisions": "🎯 Решения и договорённости",
    "glossary": "📝 Глоссарий терминов",
    "stats": "📊 Статистика текста",
    "translate": "🌐 Перевод",
    "followup": "📧 Письмо по итогам",
}


async def _load_transcription(record: dict) -> str:
    """Загрузить текст транскрипции из S3 (или из БД для старых записей)."""
    s3_key = record.get("text_s3_key")
    if s3_key:
        return await asyncio.to_thread(download_text, s3_key)
    return record.get("transcription_text") or ""


async def _handle_report(
    bot: Bot, chat_id: int, message_id: str | None,
    report_type: str, record_id: str,
) -> None:
    """Генерация отчёта по record_id и отправка результата."""
    record = get_record(record_id)
    if not record:
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
        )
        return

    text = await _load_transcription(record)
    if not text.strip():
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "⚠️ Текст записи пуст.",
            attachments=[post_transcription_kb(record_id)],
        )
        return

    label = _REPORT_LABELS.get(report_type, report_type)
    status_result = await bot.send_message(chat_id=chat_id, text=f"⏳ Генерирую: {label}…")
    status_mid = None
    if status_result and status_result.message and status_result.message.body:
        status_mid = status_result.message.body.mid

    result = await asyncio.to_thread(generate_report, report_type, text)

    if not result:
        if status_mid:
            try:
                await bot.edit_message(message_id=status_mid, text=f"❌ Не удалось сгенерировать: {label}")
            except Exception:
                pass
        return

    if status_mid:
        try:
            await bot.edit_message(message_id=status_mid, text=f"✅ {label} готов!")
        except Exception:
            pass

    # Отправляем результат
    if len(result) < 4000:
        await bot.send_message(
            chat_id=chat_id, text=result,
            attachments=[post_transcription_kb(record_id)],
        )
    else:
        # Длинный текст — отправляем файлом
        import os
        import tempfile
        tmp_dir = tempfile.mkdtemp(prefix="report_")
        filename = f"{report_type}_{record['title']}.txt"
        path = os.path.join(tmp_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(result)
        await bot.send_message(
            chat_id=chat_id,
            text=f"📄 {label}",
            attachments=[InputMedia(path=path), post_transcription_kb(record_id)],
        )
        try:
            os.remove(path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


async def _start_qa_mode(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, record_id: str,
) -> None:
    """Перевести пользователя в режим вопросов по тексту."""
    record = get_record(record_id)
    if not record:
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
        )
        return

    fsm.set_state(user_id, UserState.WAITING_FOR_QUESTION)
    fsm.update_data(user_id, qa_record_id=record_id)

    kb = inline_keyboard([
        [callback_button("🔙 Назад к действиям", f"questions:back:{record_id}")],
    ])
    await edit_or_send_logo(
        bot, chat_id, message_id,
        "❓ Задай любой вопрос по тексту — я отвечу на основе содержания записи.\n\n"
        "Просто напиши свой вопрос:",
        attachments=[kb],
    )


async def _show_main_menu(bot: Bot, chat_id: int, message_id: str | None) -> None:
    await edit_or_send_logo(
        bot, chat_id, message_id, MAIN_MENU_TEXT,
        attachments=[main_menu_kb()],
    )


async def _handle_onboarding(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, payload: str,
) -> None:
    parts = payload.split(":")
    if len(parts) == 3 and parts[1] == "step":
        step = int(parts[2])
        text = ONBOARDING_MESSAGES.get(step, "")
        if text:
            await edit_or_send_logo(
                bot, chat_id, message_id, text,
                attachments=[onboarding_kb(step)],
            )
        if step == 3:
            set_user_onboarded(user_id)


async def _handle_scenario(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, payload: str,
) -> None:
    scenario = payload.split(":", 1)[1]

    if scenario == "record":
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "🎤 Готова слушать! Запиши голосовое сообщение — я сразу его расшифрую ✨",
            attachments=[back_to_menu_kb()],
            image="voice_message",
        )

    elif scenario == "upload":
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "📤 Отправь мне файл или ссылку — я приму почти всё!\n\n"
            "🎵 Аудио: MP3, WAV, OGG, FLAC, M4A\n"
            "🎬 Видео: MP4, AVI, MOV, MKV, WebM\n"
            "🔗 Ссылки: YouTube, TikTok, VK, Instagram и другие",
            attachments=[back_to_menu_kb()],
            image="send_file",
        )

    elif scenario == "records":
        records = get_user_records(user_id, limit=100)
        if not records:
            kb = inline_keyboard([
                [callback_button("🎤 Записать аудио", "scenario:record")],
                [callback_button("🔙 Главное меню", "menu:main")],
            ])
            await edit_or_send_logo(
                bot, chat_id, message_id,
                "📁 Здесь пока пусто. Запиши первое аудио — и оно появится тут!",
                attachments=[kb],
                image="my_notes",
            )
        else:
            await edit_or_send_logo(
                bot, chat_id, message_id,
                f"📁 Твои записи ({len(records)} шт.):",
                attachments=[records_list_kb(records, page=0)],
                image="my_notes",
            )

    elif scenario == "referral":
        await _show_referral(bot, chat_id, message_id, user_id)

    elif scenario == "plans":
        plan_info = get_user_plan_info(user_id)
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "⭐ Выбери тариф, который подходит именно тебе:",
            attachments=[plans_kb(current_code=plan_info["code"])],
            image="payments",
        )

    elif scenario == "help":
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "❓ Чем могу помочь?",
            attachments=[help_kb()],
            image="faq",
        )


async def _handle_record(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, payload: str,
) -> None:
    parts = payload.split(":", 2)
    if len(parts) < 3:
        return
    action, record_id = parts[1], parts[2]

    record = get_record(record_id)
    if not record:
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "⚠️ Запись не найдена.",
            attachments=[back_to_menu_kb()],
            image="my_notes",
        )
        return

    if action == "open":
        title = record["title"]
        date = record["created_at"][:10] if record.get("created_at") else ""
        dur = record.get("duration_seconds")
        dur_str = f"{dur // 60}:{dur % 60:02d}" if dur else "—"
        text = f"📄 {title}\n📅 {date}\n⏱ {dur_str}"
        await edit_or_send_logo(
            bot, chat_id, message_id, text,
            attachments=[record_card_kb(record_id)],
            image="my_notes",
        )

    elif action == "view":
        text = await _load_transcription(record) or "Текст не найден."
        if len(text) > 4000:
            text = text[:3980] + "…\n\n(текст обрезан)"
        await bot.send_message(
            chat_id=chat_id, text=text,
            attachments=[record_card_kb(record_id)],
        )

    elif action == "actions":
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "✅ Что сделать с текстом?",
            attachments=[post_transcription_kb(record_id)],
            image="my_notes",
        )

    elif action == "delete":
        title = record["title"]
        await edit_or_send_logo(
            bot, chat_id, message_id,
            f"🗑️ Удалить запись «{title}»?\nЭто действие нельзя отменить.",
            attachments=[delete_confirm_kb(record_id)],
            image="my_notes",
        )

    elif action == "confirm_delete":
        s3_key = record.get("text_s3_key")
        if s3_key:
            try:
                await asyncio.to_thread(delete_object, s3_key)
            except Exception as exc:
                logger.warning("Не удалось удалить S3 объект %s: %s", s3_key, exc)
        delete_record(record_id)
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "🗑️ Запись удалена.",
            attachments=[back_to_menu_kb()],
            image="my_notes",
        )

    elif action == "rename":
        fsm.set_state(user_id, UserState.WAITING_FOR_TITLE)
        fsm.update_data(user_id, rename_record_id=record_id)
        await edit_or_send_logo(
            bot, chat_id, message_id,
            "✏️ Отправь новое название для записи:",
            attachments=[back_to_menu_kb()],
            image="my_notes",
        )

    elif action == "download":
        s3_key = record.get("text_s3_key")
        if s3_key:
            # Генерируем presigned URL (действует 1 час) — не скачиваем через бот
            url = await asyncio.to_thread(get_presigned_url, s3_key, 3600)
            if url:
                kb = inline_keyboard([
                    [link_button(f"⬇️ Скачать «{record['title']}»", url)],
                    [callback_button("🔙 Назад", f"record:open:{record_id}")],
                ])
                await bot.send_message(
                    chat_id=chat_id,
                    text="📄 Ссылка действует 1 час:",
                    attachments=[kb],
                )
                return
            # Fallback: генерация presigned URL не удалась — отдаём файлом

        text = await _load_transcription(record)
        if not text:
            await bot.send_message(chat_id=chat_id, text="⚠️ Текст записи пуст.")
            return
        import os
        import tempfile
        tmp_dir = tempfile.mkdtemp(prefix="download_")
        filename = f"{record['title']}.txt"
        path = os.path.join(tmp_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        await bot.send_message(
            chat_id=chat_id,
            text=f"📄 {record['title']}",
            attachments=[InputMedia(path=path)],
        )
        try:
            os.remove(path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


async def _handle_settings(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, payload: str,
) -> None:
    parts = payload.split(":")

    if len(parts) == 2:
        param = parts[1]
        if param == "lang":
            kb = inline_keyboard([
                [callback_button("🤖 Авто", "settings:lang:auto")],
                [callback_button("🇷🇺 Русский", "settings:lang:ru")],
                [callback_button("🇬🇧 English", "settings:lang:en")],
                [callback_button("🔙 Назад", "settings:back")],
            ])
            await edit_or_send_logo(bot, chat_id, message_id,
                                    "🌐 Выбери язык транскрибации:", attachments=[kb])
        elif param == "diarization":
            kb = inline_keyboard([
                [callback_button("✅ Вкл", "settings:diarization:on")],
                [callback_button("❌ Выкл", "settings:diarization:off")],
                [callback_button("🔙 Назад", "settings:back")],
            ])
            await edit_or_send_logo(bot, chat_id, message_id,
                                    "👥 Разделение по спикерам:", attachments=[kb])
        elif param == "export":
            kb = inline_keyboard([
                [callback_button("TXT", "settings:export:txt")],
                [callback_button("DOCX", "settings:export:docx")],
                [callback_button("PDF", "settings:export:pdf")],
                [callback_button("🔙 Назад", "settings:back")],
            ])
            await edit_or_send_logo(bot, chat_id, message_id,
                                    "📤 Формат экспорта по умолчанию:", attachments=[kb])
        elif param == "autotitle":
            kb = inline_keyboard([
                [callback_button("✅ Вкл (дата+тема)", "settings:autotitle:on")],
                [callback_button("❌ Выкл", "settings:autotitle:off")],
                [callback_button("🔙 Назад", "settings:back")],
            ])
            await edit_or_send_logo(bot, chat_id, message_id,
                                    "⏰ Авто-название:", attachments=[kb])
        elif param == "back":
            s = get_user_settings(user_id)
            await edit_or_send_logo(bot, chat_id, message_id,
                                    "⚙️ Настройки:", attachments=[settings_kb(s)])
        return

    if len(parts) == 3:
        param, value = parts[1], parts[2]
        if param == "lang":
            update_user_setting(user_id, "transcription_language", value)
        elif param == "diarization":
            update_user_setting(user_id, "diarization", 1 if value == "on" else 0)
        elif param == "export":
            update_user_setting(user_id, "export_format", value)
        elif param == "autotitle":
            update_user_setting(user_id, "auto_title", 1 if value == "on" else 0)

        s = get_user_settings(user_id)
        await edit_or_send_logo(bot, chat_id, message_id,
                                "✅ Настройки обновлены!\n\n⚙️ Настройки:",
                                attachments=[settings_kb(s)])


# ── Тарифы и оплата ──────────────────────────────────────

async def _handle_plan(
    bot: Bot, chat_id: int, message_id: str | None,
    user_id: int, payload: str,
) -> None:
    """Обработка callback'ов plan:current:{code}, plan:buy:{code}, plan:pay:{code}."""
    parts = payload.split(":")

    if len(parts) >= 3 and parts[1] == "current":
        plan_info = get_user_plan_info(user_id)
        balance = plan_info["balance"]
        balance_str = "безлимит" if balance == -1 else f"{balance} мин"
        text = (
            f"📋 Твой тариф: {plan_info['name']}\n\n"
            f"⏱ Остаток: {balance_str}\n"
        )
        await edit_or_send_logo(
            bot, chat_id, message_id, text,
            attachments=[plans_kb(current_code=plan_info["code"])],
            image="payments",
        )
        return

    if len(parts) >= 3 and parts[1] == "buy":
        plan_code = parts[2]
        plan = PLANS.get(plan_code)
        if not plan:
            await edit_or_send_logo(
                bot, chat_id, message_id,
                "⚠️ Тариф не найден.",
                attachments=[back_to_menu_kb()],
            )
            return

        plan_name, plan_minutes, plan_price = plan
        if plan_price <= 0:
            await edit_or_send_logo(
                bot, chat_id, message_id,
                "🌿 Бесплатный тариф уже активен!",
                attachments=[back_to_menu_kb()],
            )
            return

        minutes_str = "безлимит" if plan_minutes == -1 else f"+{plan_minutes} мин"

        kb = inline_keyboard([
            [callback_button(f"💳 Оплатить {plan_price}₽", f"plan:pay:{plan_code}")],
            [callback_button("🔙 Назад к тарифам", "scenario:plans")],
        ])
        await edit_or_send_logo(
            bot, chat_id, message_id,
            f"🛒 Тариф «{plan_name}»\n\n"
            f"📦 {minutes_str} транскрибации\n"
            f"💰 Стоимость: {plan_price}₽\n\n"
            f"Нажми «Оплатить» для перехода к оплате.",
            attachments=[kb],
        )
        return

    if len(parts) >= 3 and parts[1] == "pay":
        plan_code = parts[2]
        plan = PLANS.get(plan_code)
        if not plan:
            await edit_or_send_logo(
                bot, chat_id, message_id,
                "⚠️ Тариф не найден.",
                attachments=[back_to_menu_kb()],
            )
            return

        plan_name, _, plan_price = plan

        await bot.send_message(chat_id=chat_id, text="⏳ Создаю платёж…")

        result = await asyncio.to_thread(
            create_payment, plan_price, f"Тариф «{plan_name}» — {plan_price}₽"
        )
        if not result:
            await bot.send_message(
                chat_id=chat_id,
                text="❌ Не удалось создать платёж. Попробуй позже.",
            )
            return

        payment_id, payment_url = result

        try:
            save_payment(payment_id, user_id, plan_price, subscription_code=plan_code)
        except Exception as exc:
            logger.error("Ошибка сохранения платежа %s: %s", payment_id, exc)

        kb = inline_keyboard([
            [link_button("💳 Оплатить", payment_url)],
            [callback_button("🔙 Главное меню", "menu:main")],
        ])
        await bot.send_message(
            chat_id=chat_id,
            text="Нажми кнопку ниже для оплаты:",
            attachments=[kb],
        )

        # Запускаем поллинг статуса платежа
        loop = asyncio.get_running_loop()
        threading.Thread(
            target=_poll_plan_payment,
            args=(bot, loop, chat_id, user_id, payment_id, plan_code),
            daemon=True,
        ).start()


def _poll_plan_payment(
    bot: Bot,
    loop: asyncio.AbstractEventLoop,
    chat_id: int,
    user_id: int,
    payment_id: str,
    plan_code: str,
) -> None:
    """Поллинг статуса платежа каждые 5 сек, до 10 минут."""
    plan = PLANS.get(plan_code)
    plan_name = plan[0] if plan else plan_code
    deadline = time.time() + 600

    while time.time() < deadline:
        time.sleep(5)
        try:
            status = get_payment_status(payment_id)
        except Exception as exc:
            logger.error("Ошибка проверки статуса платежа %s: %s", payment_id, exc)
            continue

        if status == "succeeded":
            try:
                mark_payment_paid(payment_id, user_id, subscription_code=plan_code)
                new_balance = get_user_balance(user_id)
                bal_str = "безлимит" if new_balance == -1 else f"{new_balance} мин"
                asyncio.run_coroutine_threadsafe(
                    bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"✅ Оплата прошла успешно!\n"
                            f"Тариф «{plan_name}» активирован.\n"
                            f"Твой баланс: {bal_str}"
                        ),
                    ),
                    loop,
                )
            except Exception as exc:
                logger.error("Ошибка зачисления платежа %s: %s", payment_id, exc)
            return

        if status == "canceled":
            asyncio.run_coroutine_threadsafe(
                bot.send_message(chat_id=chat_id, text="❌ Платёж отменён."),
                loop,
            )
            return


# ── Реферальная программа ─────────────────────────────────

async def _show_referral(
    bot: Bot, chat_id: int, message_id: str | None, user_id: int,
) -> None:
    """Показать реферальную ссылку и статистику."""
    ref_code = get_user_ref_code(user_id)
    count = get_referral_count(user_id)
    earned = get_referral_minutes_earned(user_id)

    ref_link = f"{MAX_BOT_LINK}?start=ref_{ref_code}"
    text = (
        f"💌 Пригласи друга!\n\n"
        f"Поделись ссылкой — и вы оба получите по +60 минут бесплатно.\n\n"
        f"🔗 Твоя ссылка: {ref_link}\n\n"
        f"👥 Приглашено: {count}\n"
        f"⏱ Заработано минут: {earned}"
    )
    kb = inline_keyboard([
        [callback_button("🔙 Главное меню", "menu:main")],
    ])
    await edit_or_send_logo(
        bot, chat_id, message_id, text,
        attachments=[kb],
        image="invite_friend",
    )
