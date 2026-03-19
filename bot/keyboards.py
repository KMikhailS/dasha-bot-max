"""Все клавиатуры бота (MAX inline_keyboard format)."""

from maxapi.types import CallbackButton, LinkButton, ButtonsPayload
from maxapi.types.attachments.attachment import Attachment


def callback_button(text: str, payload: str) -> CallbackButton:
    """Inline button that triggers a callback with payload."""
    return CallbackButton(text=text, payload=payload)


def link_button(text: str, url: str) -> LinkButton:
    """Inline button that opens a URL."""
    return LinkButton(text=text, url=url)


def inline_keyboard(buttons: list[list]) -> Attachment:
    """Wrap button rows into a packed Attachment ready for send_message."""
    return ButtonsPayload(buttons=buttons).pack()


def main_menu_kb() -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("🎤 Записать аудио", "scenario:record")],
        [callback_button("📤 Загрузить файл", "scenario:upload")],
        [callback_button("📁 Мои записи", "scenario:records")],
        [callback_button("💌 Пригласи друга", "scenario:referral")],
        [callback_button("⭐ Тарифы", "scenario:plans")],
        [callback_button("❓ Помощь", "scenario:help")],
    ])


def onboarding_kb(step: int) -> ButtonsPayload:
    if step == 1:
        return inline_keyboard([
            [callback_button("Далее ▶", "onboarding:step:2")],
        ])
    if step == 2:
        return inline_keyboard([
            [callback_button("Круто! Далее ▶", "onboarding:step:3")],
        ])
    # step 3
    return inline_keyboard([
        [callback_button("🚀 Начать!", "menu:main")],
    ])


ONBOARDING_MESSAGES = {
    1: "Привет! Я Даша 👋 Я превращаю голос в текст за секунды. Встречи, лекции, заметки — всё сохраню.",
    2: "Могу сделать саммари, протокол, конспект, выделить задачи и ещё 10+ форматов.",
    3: "Тебе доступно 30 бесплатных минут. Давай начнём!",
}


def back_to_menu_kb() -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("🔙 Главное меню", "menu:main")],
    ])


def post_transcription_kb(record_id: str) -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("✨ Краткий конспект", f"summary:gen:{record_id}")],
        [callback_button("💡 Ключевые инсайты", f"report:insights:{record_id}")],
        [callback_button("✅ Список задач", f"report:action_items:{record_id}")],
        [callback_button("❓ Вопросы к тексту", f"questions:gen:{record_id}")],
        [callback_button("🔙 Назад к записи", f"record:open:{record_id}")],
    ])


def reports_submenu_kb(record_id: str) -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("🧠 Mind Map", f"report:mind_map:{record_id}")],
        [callback_button("📈 SWOT-анализ", f"report:swot:{record_id}")],
        [callback_button("🕒 Timeline", f"report:timeline:{record_id}")],
        [callback_button("🗣️ Цитаты спикеров", f"report:quotes:{record_id}")],
        [callback_button("🎯 Решения и договорённости", f"report:decisions:{record_id}")],
        [callback_button("📝 Глоссарий терминов", f"report:glossary:{record_id}")],
        [callback_button("📊 Статистика текста", f"report:stats:{record_id}")],
        [callback_button("🌐 Перевод", f"report:translate:{record_id}")],
        [callback_button("📧 Письмо по итогам", f"report:followup:{record_id}")],
        [callback_button("🔙 Назад к действиям", f"record:actions:{record_id}")],
    ])


def plans_kb(current_code: str = "free") -> ButtonsPayload:
    plans = [
        ("free", "🌿 Free — 30 мин", 0),
        ("basic", "💜 Basic — 300 мин / 299₽", 299),
        ("pro", "💎 Pro — 1000 мин / 699₽", 699),
        ("unlimited", "🚀 Unlimited — безлимит / 1490₽", 1490),
    ]
    buttons = []
    for code, label, price in plans:
        if code == current_code:
            buttons.append([callback_button(f"{label} ✅", f"plan:current:{code}")])
        elif price > 0:
            buttons.append([callback_button(label, f"plan:buy:{code}")])
        else:
            buttons.append([callback_button(label, f"plan:current:{code}")])
    buttons.append([callback_button("🔙 Главное меню", "menu:main")])
    return inline_keyboard(buttons)


def help_kb() -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("🤔 Как записать аудио?", "help:faq:record")],
        [callback_button("📎 Какие форматы поддерживаются?", "help:faq:formats")],
        [callback_button("🌐 Как загрузить с YouTube?", "help:faq:youtube")],
        [callback_button("💳 Как оплатить?", "help:faq:payment")],
        [callback_button("👤 Связаться с поддержкой", "help:faq:support")],
        [callback_button("🔙 Главное меню", "menu:main")],
    ])


def settings_kb(settings: dict) -> ButtonsPayload:
    lang = settings.get("transcription_language", "ru")
    lang_label = {"ru": "🇷🇺 Русский", "en": "🇬🇧 English", "auto": "🤖 Авто"}.get(lang, lang)
    diar = "✅ Вкл" if settings.get("diarization") else "❌ Выкл"
    fmt = settings.get("export_format", "txt").upper()
    auto_t = "✅ Вкл" if settings.get("auto_title", 1) else "❌ Выкл"

    return inline_keyboard([
        [callback_button(f"🌐 Язык: {lang_label}", "settings:lang")],
        [callback_button(f"👥 Спикеры: {diar}", "settings:diarization")],
        [callback_button(f"📤 Экспорт: {fmt}", "settings:export")],
        [callback_button(f"⏰ Авто-название: {auto_t}", "settings:autotitle")],
        [callback_button("🔙 Главное меню", "menu:main")],
    ])


RECORDS_PAGE_SIZE = 5


def records_list_kb(records: list[dict], page: int = 0) -> ButtonsPayload:
    total = len(records)
    start = page * RECORDS_PAGE_SIZE
    end = start + RECORDS_PAGE_SIZE
    page_records = records[start:end]

    buttons = []
    for r in page_records:
        date = r["created_at"][:10] if r.get("created_at") else ""
        label = f"{r['title']} · {date}"
        if len(label) > 60:
            label = label[:57] + "…"
        buttons.append([callback_button(label, f"record:open:{r['id']}")])

    # Навигация по страницам
    nav = []
    if page > 0:
        nav.append(callback_button("◀ Назад", f"records:page:{page - 1}"))
    if end < total:
        nav.append(callback_button("Вперёд ▶", f"records:page:{page + 1}"))
    if nav:
        buttons.append(nav)

    buttons.append([callback_button("🔙 Главное меню", "menu:main")])
    return inline_keyboard(buttons)


def record_card_kb(record_id: str) -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("👀 Посмотреть текст", f"record:view:{record_id}")],
        [callback_button("✨ Действия", f"record:actions:{record_id}")],
        [callback_button("✏️ Переименовать", f"record:rename:{record_id}")],
        [callback_button("📥 Скачать (.txt)", f"record:download:{record_id}")],
        [callback_button("🗑️ Удалить", f"record:delete:{record_id}")],
        [callback_button("🔙 К списку записей", "scenario:records")],
    ])


def delete_confirm_kb(record_id: str) -> ButtonsPayload:
    return inline_keyboard([
        [callback_button("🗑️ Да, удалить", f"record:confirm_delete:{record_id}")],
        [callback_button("🔙 Отмена", f"record:open:{record_id}")],
    ])


def error_kb(error_type: str) -> ButtonsPayload:
    if error_type == "transcription_error":
        return inline_keyboard([
            [callback_button("🔙 Главное меню", "menu:main")],
        ])
    if error_type == "unsupported_format":
        return inline_keyboard([
            [callback_button("📤 Загрузить другой файл", "scenario:upload")],
            [callback_button("🔙 Главное меню", "menu:main")],
        ])
    if error_type == "limit_exceeded":
        return inline_keyboard([
            [callback_button("💌 Пригласить друга", "scenario:referral")],
            [callback_button("⭐ Выбрать тариф", "scenario:plans")],
        ])
    if error_type == "unavailable_link":
        return inline_keyboard([
            [callback_button("📤 Попробовать снова", "scenario:upload")],
            [callback_button("🔙 Главное меню", "menu:main")],
        ])
    return back_to_menu_kb()
