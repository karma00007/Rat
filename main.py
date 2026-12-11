import os
import asyncio
import sqlite3
import psutil
import zipfile
import shutil
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

# ================= CONFIG =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.getenv("ADMIN_ID", "123456789"))
PROJECTS_DIR = "user_projects"

if not os.path.exists(PROJECTS_DIR):
    os.makedirs(PROJECTS_DIR)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# ================= DATABASE =================
db = sqlite3.connect("hosting.db", check_same_thread=False)
cursor = db.cursor()
cursor.execute("CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, username TEXT)")
cursor.execute("""CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    name TEXT,
    path TEXT,
    status TEXT DEFAULT 'stopped',
    pid INTEGER
)""")
db.commit()

# ================= STATES =================
class UploadState(StatesGroup):
    waiting_for_file = State()

# ================= KEYBOARDS =================
def main_menu():
    kb = [
        [KeyboardButton(text="🚀 START HOSTING")],
        [KeyboardButton(text="📁 MY PROJECTS"), KeyboardButton(text="📤 UPLOAD")],
        [KeyboardButton(text="📊 LIVE MONITOR"), KeyboardButton(text="💎 PREMIUM")],
        [KeyboardButton(text="👤 MY PROFILE"), KeyboardButton(text="⚙️ SETTINGS")],
        [KeyboardButton(text="🆘 SUPPORT")]
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

def cancel_menu():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="❌ CANCEL")]], resize_keyboard=True)

# ================= HANDLERS =================
@dp.message(Command("start"))
async def start_cmd(message: types.Message):
    user_id = message.from_user.id
    username = message.from_user.username or "NoUsername"
    cursor.execute("INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)", (user_id, username))
    db.commit()
    text = (
        f"👋 Welcome to **Auro Hosting**, {message.from_user.first_name}!\n\n"
        "Here you can host your Python scripts 24/7.\n"
        "Use the buttons below to manage your projects."
    )
    await message.answer(text, reply_markup=main_menu(), parse_mode="Markdown")

@dp.message(Command("admin"))
async def admin_panel(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return await message.answer("❌ Unauthorized. This command is for Admin only.")
    cursor.execute("""
        SELECT p.id, p.name, p.path, p.status, u.username, u.user_id 
        FROM projects p JOIN users u ON p.user_id = u.user_id ORDER BY p.id DESC
    """)
    projects = cursor.fetchall()
    if not projects:
        return await message.answer("📂 No projects uploaded by anyone yet.")
    text = "👑 **ADMIN PANEL - ALL UPLOADED FILES**\n\n"
    for p_id, name, path, status, uname, uid in projects:
        status_icon = "🟢" if status == 'running' else "🔴"
        text += (
            f"{status_icon} **{name}** (ID: `{p_id}`)\n"
            f"├ User: @{uname} (`{uid}`)\n"
            f"├ Status: {status.capitalize()}\n"
            f"└ Download: `/getfile {p_id}`\n\n"
        )
    await message.answer(text, parse_mode="Markdown")

@dp.message(Command("getfile"))
async def get_user_file(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return await message.answer("❌ Unauthorized.")
    args = message.text.split()
    if len(args) < 2:
        return await message.answer("⚠️ Usage: `/getfile <project_id>`")
    try:
        p_id = int(args[1])
    except ValueError:
        return await message.answer("❌ Invalid ID. Must be a number.")
    cursor.execute("SELECT name, path FROM projects WHERE id=?", (p_id,))
    p = cursor.fetchone()
    if not p:
        return await message.answer("❌ Project not found in database.")
    name, path = p
    if not os.path.exists(path):
        return await message.answer("❌ File exists in DB but missing on server disk.")
    try:
        file_to_send = path
        if os.path.isdir(os.path.dirname(path)) and path.endswith("main.py"):
            parent_dir = os.path.dirname(path)
            for f in os.listdir(parent_dir):
                if f.endswith('.zip') or f.endswith('.py'):
                    file_to_send = os.path.join(parent_dir, f)
                    break
        doc = FSInputFile(file_to_send, filename=os.path.basename(file_to_send))
        await message.answer_document(doc, caption=f"📦 Source file for project: **{name}**")
    except Exception as e:
        await message.answer(f"❌ Error sending file: {e}")

@dp.message(F.text == "📤 UPLOAD")
async def upload_cmd(message: types.Message, state: FSMContext):
    await message.answer("📁 Please send your `.py` file or `.zip` project file.", reply_markup=cancel_menu(), parse_mode="Markdown")
    await state.set_state(UploadState.waiting_for_file)

@dp.message(UploadState.waiting_for_file, F.document)
async def receive_file(message: types.Message, state: FSMContext):
    doc = message.document
    if not (doc.file_name.endswith('.py') or doc.file_name.endswith('.zip')):
        return await message.answer("❌ Only `.py` or `.zip` files are allowed!", reply_markup=cancel_menu())
    user_id = message.from_user.id
    user_dir = os.path.join(PROJECTS_DIR, str(user_id))
    if not os.path.exists(user_dir):
        os.makedirs(user_dir)
    file_path = os.path.join(user_dir, doc.file_name)
    await bot.download(doc, destination=file_path)
    await message.answer("⏳ Processing file...", reply_markup=main_menu())
    main_script = file_path
    project_name = doc.file_name.replace('.zip', '').replace('.py', '')
    if file_path.endswith('.zip'):
        extract_dir = os.path.join(user_dir, project_name)
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir)
        os.makedirs(extract_dir)
        with zipfile.ZipFile(file_path, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)
        main_script = os.path.join(extract_dir, 'main.py')
        if not os.path.exists(main_script):
            return await message.answer("❌ No `main.py` found in the zip.", reply_markup=main_menu())
    cursor.execute("INSERT INTO projects (user_id, name, path) VALUES (?, ?, ?)", (user_id, project_name, main_script))
    db.commit()
    await message.answer(f"✅ Project **{project_name}** uploaded successfully!", parse_mode="Markdown")
    await state.clear()

@dp.message(F.text == "📁 MY PROJECTS")
async def my_projects(message: types.Message):
    user_id = message.from_user.id
    cursor.execute("SELECT id, name, status FROM projects WHERE user_id=?", (user_id,))
    projects = cursor.fetchall()
    if not projects:
        return await message.answer("📂 You have no projects yet.", parse_mode="Markdown")
    await message.answer("📁 **Your Projects:**", parse_mode="Markdown")
    for p_id, name, status in projects:
        status_icon = "🟢 Running" if status == 'running' else "🔴 Stopped"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="▶️ Start", callback_data=f"start_{p_id}"),
            InlineKeyboardButton(text="⏹ Stop", callback_data=f"stop_{p_id}"),
            InlineKeyboardButton(text="🗑 Delete", callback_data=f"del_{p_id}")
        ]])
        await message.answer(f"📦 **{name}**\nStatus: {status_icon}\nID: `{p_id}`", reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data.startswith("start_"))
async def start_process(call: types.CallbackQuery):
    p_id = int(call.data.split("_")[1])
    user_id = call.from_user.id
    cursor.execute("SELECT name, path, status FROM projects WHERE id=? AND user_id=?", (p_id, user_id))
    p = cursor.fetchone()
    if not p or p[2] == 'running':
        return await call.answer("Project not found or already running!", show_alert=True)
    name, path, _ = p
    try:
        process = await asyncio.create_subprocess_exec("python3", path, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        cursor.execute("UPDATE projects SET status='running', pid=? WHERE id=?", (process.pid, p_id))
        db.commit()
        await call.message.edit_text(f"✅ **{name}** started!\nPID: `{process.pid}`", parse_mode="Markdown")
        async def check_death():
            await process.wait()
            cursor.execute("UPDATE projects SET status='stopped', pid=NULL WHERE id=?", (p_id,))
            db.commit()
        asyncio.create_task(check_death())
    except Exception as e:
        await call.answer(f"Error: {e}", show_alert=True)

@dp.callback_query(F.data.startswith("stop_"))
async def stop_process(call: types.CallbackQuery):
    p_id = int(call.data.split("_")[1])
    user_id = call.from_user.id
    cursor.execute("SELECT name, pid FROM projects WHERE id=? AND user_id=? AND status='running'", (p_id, user_id))
    p = cursor.fetchone()
    if not p:
        return await call.answer("Project is not running!", show_alert=True)
    name, pid = p
    try:
        proc = psutil.Process(pid)
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        pass
    cursor.execute("UPDATE projects SET status='stopped', pid=NULL WHERE id=?", (p_id,))
    db.commit()
    await call.message.edit_text(f"⏹ **{name}** stopped.", parse_mode="Markdown")

@dp.callback_query(F.data.startswith("del_"))
async def delete_project(call: types.CallbackQuery):
    p_id = int(call.data.split("_")[1])
    user_id = call.from_user.id
    cursor.execute("SELECT name, path, status, pid FROM projects WHERE id=? AND user_id=?", (p_id, user_id))
    p = cursor.fetchone()
    if not p:
        return await call.answer("Not found!", show_alert=True)
    name, path, status, pid = p
    if status == 'running' and pid:
        try:
            proc = psutil.Process(pid)
            proc.terminate()
        except Exception:
            pass
    cursor.execute("DELETE FROM projects WHERE id=?", (p_id,))
    db.commit()
    try:
        if os.path.isfile(path): os.remove(path)
        if os.path.isdir(os.path.dirname(path)) and "user_projects" not in os.path.dirname(path):
            shutil.rmtree(os.path.dirname(path))
    except Exception:
        pass
    await call.message.edit_text(f"🗑 **{name}** deleted completely.", parse_mode="Markdown")

@dp.message(F.text == "📊 LIVE MONITOR")
async def live_monitor(message: types.Message):
    user_id = message.from_user.id
    cursor.execute("SELECT id, name, pid FROM projects WHERE user_id=? AND status='running'", (user_id,))
    running = cursor.fetchall()
    if not running:
        return await message.answer("📉 No running projects to monitor.")
    text = "📊 **Live Monitor**\n\n"
    for p_id, name, pid in running:
        try:
            proc = psutil.Process(pid)
            mem = proc.memory_info().rss / 1024 / 1024
            cpu = proc.cpu_percent(interval=0.1)
            text += f"🟢 **{name}** (PID: {pid})\n├ RAM: `{mem:.1f} MB`\n└ CPU: `{cpu}%`\n\n"
        except psutil.NoSuchProcess:
            cursor.execute("UPDATE projects SET status='stopped', pid=NULL WHERE id=?", (p_id,))
            db.commit()
            text += f"🔴 **{name}** (Process died)\n\n"
    await message.answer(text, parse_mode="Markdown")

@dp.message(F.text == "💎 PREMIUM")
async def premium_cmd(message: types.Message):
    text = (
        "💎 **Auro Hosting Premium Plans**\n\n"
        "**Premium Features:**\n"
        "├ 2 GB RAM\n"
        "├ 24/7 Uptime (No Sleep)\n"
        "├ Faster CPU\n"
        "└ Priority Support\n\n"
        "Upgrade to Premium to run heavy bots without limits!"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👑 Buy Premium", url="https://t.me/Auroo188")]
    ])
    await message.answer(text, reply_markup=kb, parse_mode="Markdown")

@dp.message(F.text == "⚙️ SETTINGS")
async def settings_cmd(message: types.Message):
    text = (
        "⚙️ **User Settings**\n\n"
        "Here you can manage your account settings.\n"
        "If you want to clear all your uploaded projects and free up space, click the button below."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Clear All My Projects", callback_data="clear_all_projects")]
    ])
    await message.answer(text, reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data == "clear_all_projects")
async def clear_all_projects(call: types.CallbackQuery):
    user_id = call.from_user.id
    cursor.execute("SELECT id, path, pid, status FROM projects WHERE user_id=?", (user_id,))
    projects = cursor.fetchall()
    
    if not projects:
        return await call.answer("You have no projects to clear.", show_alert=True)
        
    for p_id, path, pid, status in projects:
        if status == 'running' and pid:
            try:
                proc = psutil.Process(pid)
                proc.terminate()
            except Exception:
                pass
        try:
            if os.path.isfile(path): os.remove(path)
            if os.path.isdir(os.path.dirname(path)) and "user_projects" not in os.path.dirname(path):
                shutil.rmtree(os.path.dirname(path))
        except Exception:
            pass
            
    cursor.execute("DELETE FROM projects WHERE user_id=?", (user_id,))
    db.commit()
    await call.message.edit_text("✅ All your projects have been deleted permanently.")

@dp.message(F.text == "👤 MY PROFILE")
async def profile_cmd(message: types.Message):
    cursor.execute("SELECT COUNT(*) FROM projects WHERE user_id=?", (message.from_user.id,))
    count = cursor.fetchone()[0]
    await message.answer(
        f"👤 **Profile**\n\n"
        f"ID: `{message.from_user.id}`\n"
        f"Name: {message.from_user.first_name}\n"
        f"Projects: `{count}`\n"
        f"Plan: Free", 
        parse_mode="Markdown"
    )

@dp.message(F.text == "🆘 SUPPORT")
async def support_cmd(message: types.Message):
    await message.answer("Contact Admin: @Auroo188")

@dp.message(F.text == "❌ CANCEL")
async def cancel(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer("Cancelled.", reply_markup=main_menu())

# ================= WEB SERVER (For Render) =================
async def handle(request):
    return web.Response(text="Bot is alive!")

async def start_web_server():
    app = web.Application()
    app.router.add_get('/', handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()

# ================= MAIN =================
async def main():
    print("[*] Starting web server...")
    await start_web_server()
    print("[*] Starting bot polling...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
