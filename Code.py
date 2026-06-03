import asyncio
import logging
import html
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode, ChatMemberStatus
import aiosqlite

# --- НАСТРОЙКИ ---
API_TOKEN = "8809615066:AAFpvgKrcQ9BcG71z2EUEcWJXCZpaOz748Q"
OWNER_ID = 8756760845  # Замените на ваш цифровой ID

# Константы кодов Telegram Slot Machine
SLOT_CODES = {
    1: "bar",
    22: "grape",
    43: "lemon",
    64: "777"
}

bot = Bot(token=API_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
DB_NAME = "bot_data.db"

# --- РАБОТА С БАЗОЙ ДАННЫХ ---
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_settings (
                chat_id INTEGER PRIMARY KEY,
                target_combo TEXT DEFAULT '777',
                required_count INTEGER DEFAULT 3,
                is_locked INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_stats (
                chat_id INTEGER,
                user_id INTEGER,
                combo_type TEXT,
                win_count INTEGER DEFAULT 0,
                PRIMARY KEY (chat_id, user_id, combo_type)
            )
        """)
        await db.commit()

async def get_chat_settings(chat_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT target_combo, required_count, is_locked FROM chat_settings WHERE chat_id = ?", 
            (chat_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {"target_combo": row[0], "required_count": row[1], "is_locked": row[2]}
            
            # Дефолтные настройки, если чата нет в БД
            await db.execute(
                "INSERT INTO chat_settings (chat_id) VALUES (?)", (chat_id,)
            )
            await db.commit()
            return {"target_combo": "777", "required_count": 3, "is_locked": 0}

# --- ФИЛЬТРЫ И ПРОВЕРКИ ---
async def is_admin_or_owner(message: types.Message) -> bool:
    if message.from_user.id == OWNER_ID:
        return True
    if message.chat.type in ["group", "supergroup"]:
        member = await message.chat.get_member(message.from_user.id)
        if member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR]:
            return True
    return False

# --- ОБРАБОТЧИКИ КОМАНД ---

@dp.message(Command("setcombo"))
async def cmd_setcombo(message: types.Message):
    if not await is_admin_or_owner(message):
        return
    
    args = message.text.split()
    if len(args) < 2 or args[1].lower() not in ["777", "bar", "grape", "lemon", "any"]:
        await message.reply("Использование: <code>/setcombo [777 | bar | grape | lemon | any]</code>")
        return
    
    combo = args[1].lower()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO chat_settings (chat_id, target_combo) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET target_combo = excluded.target_combo",
            (message.chat.id, combo)
        )
        await db.commit()
    
    await message.reply(f"🎯 Выигрышная комбинация установлена на: <b>{combo}</b>")

@dp.message(Command("setcount"))
async def cmd_setcount(message: types.Message):
    if not await is_admin_or_owner(message):
        return
    
    args = message.text.split()
    if len(args) < 2 or not args[1].isdigit():
        await message.reply("Использование: <code>/setcount [число]</code>")
        return
    
    count = int(args[1])
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO chat_settings (chat_id, required_count) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET required_count = excluded.required_count",
            (message.chat.id, count)
        )
        await db.commit()
    
    await message.reply(f"🔢 Лимит побед для раунда установлен на: <b>{count}</b>")

@dp.message(Command("status"))
async def cmd_status(message: types.Message):
    if not await is_admin_or_owner(message):
        return
    
    settings = await get_chat_settings(message.chat.id)
    status_text = "🔒 Блокирован (Только чтение)" if settings["is_locked"] else "🟢 Активен"
    
    await message.reply(
        f"📊 <b>Статус текущего чата:</b>\n\n"
        f"🎯 Цель: <code>{settings['target_combo']}</code>\n"
        f"🔢 Требуется побед: <code>{settings['required_count']}</code>\n"
        f"⚡ Состояние: {status_text}"
    )

@dp.message(Command("restart"))
async def cmd_restart(message: types.Message):
    if not await is_admin_or_owner(message):
        return
    
    chat_id = message.chat.id
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE chat_settings SET is_locked = 0 WHERE chat_id = ?", (chat_id,))
        await db.execute("DELETE FROM user_stats WHERE chat_id = ?", (chat_id,))
        await db.commit()
    
    try:
        # Возвращаем стандартные права пользователям (разрешаем писать)
        await bot.set_chat_permissions(
            chat_id=chat_id,
            permissions=types.ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True
            )
        )
    except Exception as e:
        logging.error(f"Не удалось изменить права чата: {e}")
    
    await message.reply("🔄 <b>Новый раунд запущен!</b>\nСтатистика сброшена, чат разблокирован.")

# --- ЛОГИКА ИГРЫ (ОБРАБОТЧИК КУБИКОВ) ---

@dp.message(F.dice & (F.dice.emoji == "🎰"))
async def handle_slot_machine(message: types.Message):
    chat_id = message.chat.id
    settings = await get_chat_settings(chat_id)
    
    # Если чат уже заблокирован, игнорируем новые броски
    if settings["is_locked"]:
        return

    dice_value = message.dice.value
    if dice_value not in SLOT_CODES:
        return  # Невыигрышная комбинация
    
    rolled_combo = SLOT_CODES[dice_value]
    target_combo = settings["target_combo"]
    
    # Проверяем, совпадает ли комбинация с целью
    if target_combo != "any" and rolled_combo != target_combo:
        return

    user_id = message.from_user.id
    
    # Обновляем статистику игрока
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            INSERT INTO user_stats (chat_id, user_id, combo_type, win_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(chat_id, user_id, combo_type) 
            DO UPDATE SET win_count = user_stats.win_count + 1
        """, (chat_id, user_id, rolled_combo))
        
        # Получаем текущее число побед игрока
        async with db.execute(
            "SELECT win_count FROM user_stats WHERE chat_id = ? AND user_id = ? AND combo_type = ?",
            (chat_id, user_id, rolled_combo)
        ) as cursor:
            row = await cursor.fetchone()
            current_wins = row[0] if row else 1
            
        await db.commit()

    # Проверяем достижение лимита
    if current_wins >= settings["required_count"]:
        # 1. Блокируем чат (Только чтение)
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("UPDATE chat_settings SET is_locked = 1 WHERE chat_id = ?", (chat_id,))
            await db.commit()
            
        try:
            await bot.set_chat_permissions(
                chat_id=chat_id,
                permissions=types.ChatPermissions(can_send_messages=False)
            )
        except Exception as e:
            logging.error(f"Ошибка при блокировке чата {chat_id}: {e}")
            await message.reply("⚠️ Не удалось ограничить права чата. Убедитесь, что бот является администратором с правом блокировки пользователей.")

        # Экранирование данных для безопасности HTML
        user_name = html.escape(message.from_user.full_name)
        chat_title = html.escape(message.chat.title or "Группа")
        msg_url = message.get_url()
        
        # 2. Уведомление в группу
        await message.reply(
            f"🏆 <b>Игра окончена!</b>\n\n"
            f"Пользователь {user_name} достиг лимита в <b>{settings['required_count']}</b> побед(ы) "
            f"с комбинацией <b>{rolled_combo}</b>!\n\n"
            f"🔒 Чат переведен в режим <b>'Только чтение'</b>.\n"
            f"Администраторы могут перезапустить игру командой /restart."
        )
        
        # 3. Отчет владельцу
        report_text = (
            f"📢 <b>Отчет о завершении раунда</b>\n\n"
            f"📍 <b>Чат:</b> {chat_title} (ID: <code>{chat_id}</code>)\n"
            f"👤 <b>Победитель:</b> {user_name} (ID: <code>{user_id}</code>)\n"
            f"🎰 <b>Комбинация:</b> {rolled_combo}\n"
            f"🔢 <b>Всего побед:</b> {current_wins}\n"
            f"🔗 <a href='{msg_url}'>Ссылка на победный бросок</a>"
        )
        
        try:
            await bot.send_message(chat_id=OWNER_ID, text=report_text)
        except Exception as e:
            logging.error(f"Не удалось отправить отчет владельцу {OWNER_ID}: {e}")

# --- ЗАПУСК БОТА ---
async def main():
    logging.basicConfig(level=logging.INFO)
    await init_db()
    print("Бот успешно запущен и готов к работе!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
