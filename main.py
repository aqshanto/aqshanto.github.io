import os
from threading import Thread
from http.server import SimpleHTTPRequestHandler, HTTPServer
import logging
import sqlite3
import calendar
from datetime import datetime, timedelta, time as dtime
import pytz
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import Application, CommandHandler, ContextTypes, CallbackQueryHandler, ConversationHandler, MessageHandler, filters


# Enable logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)

LOCAL_TZ = pytz.timezone('Asia/Dhaka')

# Conversation States
TASK_NAME, TASK_DATE, TASK_TIME, TASK_DESC = range(4)

# --- 🎯 আপনার ফিক্সড ক্লাস রুটিন (66_O) O2 ---
FIXED_ROUTINE = [
    ("Saturday", "10:00", "KT-306", "Software Engineering"),
    ("Saturday", "11:30", "KT-318(A)", "Microprocessor and Microcontrollers"),
    ("Saturday", "14:30", "KT-221", "Financial and Managerial Accounting"),
    ("Wednesday", "11:30", "G1-022", "Computer Networks Lab (O2)"),
    ("Wednesday", "14:30", "KT-304", "Computer Networks"),
    ("Wednesday", "16:00", "KT-304", "Software Engineering"),
    ("Thursday", "11:30", "KT-516", "Microprocessor and Microcontrollers"),
    ("Thursday", "14:30", "KT-518", "Computer Networks"),
    ("Thursday", "16:00", "KT-518", "Financial and Managerial Accounting"),
]

# --- DATABASE HELPER ---
def get_db():
    conn = sqlite3.connect('university_bot.db', detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row  
    return conn

def init_db():
    db = get_db()
    cursor = db.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            task_name TEXT NOT NULL,
            deadline TIMESTAMP NOT NULL,
            description TEXT DEFAULT NULL
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS routines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            day_of_week TEXT NOT NULL,
            class_name TEXT NOT NULL,
            start_time TEXT NOT NULL,
            room_no TEXT NOT NULL
        )
    ''')
    db.commit()
    cursor.close()
    db.close()

# --- JOB LOGIC (TASKS) ---
async def send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    job = context.job
    await context.bot.send_message(chat_id=job.chat_id, text=job.data['message'], parse_mode="HTML")

def schedule_reminder_jobs(job_queue, chat_id, task_id, task_name, target_time, description=None):
    now = datetime.now(LOCAL_TZ)
    job_name = f"{chat_id}_{task_id}"
    desc_text = f"\n\n📝 <b>Notes:</b>\n<i>{description}</i>" if description else ""

    time_1_day_before = target_time - timedelta(days=1)
    if time_1_day_before > now:
        job_queue.run_once(send_reminder, when=time_1_day_before, chat_id=chat_id, name=job_name,
                           data={'message': f"🔔 <b>Reminder:</b> 1 day left to complete '{task_name}'!{desc_text}"})

    time_1_hour_before = target_time - timedelta(hours=1)
    if time_1_hour_before > now:
        job_queue.run_once(send_reminder, when=time_1_hour_before, chat_id=chat_id, name=job_name,
                           data={'message': f"⏳ <b>Urgent:</b> Only 1 hour left for '{task_name}'!{desc_text}"})

    if target_time > now:
        job_queue.run_once(send_reminder, when=target_time, chat_id=chat_id, name=job_name,
                           data={'message': f"🚨 <b>Time is up!</b> The deadline for '{task_name}' has been reached.{desc_text}"})

# --- AUTO DELETE HELPER ---
async def auto_delete_message(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Deletes any temporary message."""
    try:
        await context.bot.delete_message(chat_id=context.job.data['chat_id'], message_id=context.job.data['message_id'])
    except Exception as e:
        logging.error(f"Failed to delete message: {e}")

# --- JOB LOGIC (ROUTINES & MORNING SUMMARY) ---
async def check_class_alerts(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(LOCAL_TZ)
    current_day = now.strftime("%A")
    target_time = now + timedelta(minutes=10)
    target_time_str = target_time.strftime("%H:%M")

    db = get_db()
    cursor = db.cursor()
    cursor.execute(
        "SELECT chat_id, class_name, room_no FROM routines WHERE day_of_week = ? AND start_time = ?",
        (current_day, target_time_str)
    )
    upcoming_classes = cursor.fetchall()
    cursor.close()
    db.close()

    for cls in upcoming_classes:
        message = (
            f"⏰ <b>ক্লাস অ্যালার্ট!</b>\n\n"
            f"📚 কোর্স: <b>{cls['class_name']}</b>\n"
            f"🚪 রুম নম্বর: <code>{cls['room_no']}</code>\n"
            f"⏳ ঠিক ১০ মিনিট পর আপনার ক্লাস শুরু হতে যাচ্ছে! জলদি রেডি হয়ে নিন।"
        )
        msg = await context.bot.send_message(chat_id=cls['chat_id'], text=message, parse_mode="HTML")
        
        # ক্লাস অ্যালার্ট মেসেজটি ১০০ মিনিট পর ডিলিট হয়ে যাবে (১০ মিনিট আগে অ্যালার্ট + ৯০ মিনিটের ক্লাস)
        context.job_queue.run_once(
            auto_delete_message, 
            when=100 * 60,
            data={'chat_id': cls['chat_id'], 'message_id': msg.message_id}
        )

async def send_morning_summary(context: ContextTypes.DEFAULT_TYPE) -> None:
    now = datetime.now(LOCAL_TZ)
    current_day = now.strftime("%A")
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None)
    end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=999999).replace(tzinfo=None)

    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT chat_id FROM routines UNION SELECT chat_id FROM tasks")
    chats = [row['chat_id'] for row in cursor.fetchall()]

    for chat_id in chats:
        cursor.execute("SELECT class_name, start_time, room_no FROM routines WHERE chat_id = ? AND day_of_week = ? ORDER BY start_time ASC", (chat_id, current_day))
        todays_classes = cursor.fetchall()
        
        cursor.execute("SELECT id, task_name, deadline FROM tasks WHERE chat_id = ? AND deadline >= ? AND deadline <= ? ORDER BY deadline ASC", (chat_id, start_of_day, end_of_day))
        todays_tasks = cursor.fetchall()

        if not todays_classes and not todays_tasks:
            continue

        response = f"☀️ <b>শুভ সকাল! আজ {current_day} এর আপডেট:</b>\n\n"
        if todays_classes:
            response += "🎓 <b>আজকের ক্লাস রুটিন:</b>\n"
            for index, cls in enumerate(todays_classes, start=1):
                time_12h = datetime.strptime(cls['start_time'], "%H:%M").strftime("%I:%M %p")
                response += f"  {index}. 📘 <b>{cls['class_name']}</b>\n     ⏳ সময়: {time_12h} | 🚪 রুম: {cls['room_no']}\n"
            response += "\n"
        else:
            response += "🎓 <b>আজকের ক্লাস রুটিন:</b>\n  আজ আপনার কোনো ক্লাস নেই! 🎉\n\n"
            
        if todays_tasks:
            response += "📋 <b>আজকের অ্যাসাইনমেন্ট/টাস্ক:</b>\n"
            for index, task in enumerate(todays_tasks, start=1):
                time_f = task['deadline'].strftime("%I:%M %p")
                response += f"  {index}. 📌 <b>{task['task_name']}</b> (ID: {task['id']})\n     ⏳ ডেডলাইন: {time_f}\n"
        else:
            response += "📋 <b>আজকের অ্যাসাইনমেন্ট/টাস্ক:</b>\n  আজ কোনো টাস্কের ডেডলাইন নেই! 🥳\n"

        await context.bot.send_message(chat_id=chat_id, text=response, parse_mode="HTML")
    cursor.close()
    db.close()

# --- CALENDAR GENERATOR ---
def create_calendar(year, month):
    keyboard = []
    keyboard.append([InlineKeyboardButton(f"{calendar.month_name[month]} {year}", callback_data="IGNORE")])
    keyboard.append([InlineKeyboardButton(day, callback_data="IGNORE") for day in ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]])
    month_cal = calendar.monthcalendar(year, month)
    for week in month_cal:
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(" ", callback_data="IGNORE"))
            else:
                row.append(InlineKeyboardButton(str(day), callback_data=f"CAL:{year}-{month:02d}-{day:02d}"))
        keyboard.append(row)
    
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1
    
    keyboard.append([
        InlineKeyboardButton("⏪ Prev", callback_data=f"NAV:{prev_year}:{prev_month}"),
        InlineKeyboardButton("Next ⏩", callback_data=f"NAV:{next_year}:{next_month}")
    ])
    keyboard.append([InlineKeyboardButton("❌ Cancel", callback_data="CANCEL_TASK")])
    return InlineKeyboardMarkup(keyboard)

# --- CONVERSATIONAL HANDLERS FOR TASK ---
async def schedule_start_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="CANCEL_TASK")]])
    context.user_data['conv_msgs'] = [] 
    
    if update.callback_query:
        await update.callback_query.answer()
        msg = await update.callback_query.message.reply_text(
            "📝 <b>নতুন টাস্ক যুক্ত করা হচ্ছে...</b>\n\n"
            "প্রথমে, টাস্ক বা অ্যাসাইনমেন্টের <b>নাম</b> লিখে সেন্ড করুন:",
            parse_mode="HTML",
            reply_markup=cancel_kb
        )
    else:
        context.user_data['conv_msgs'].append(update.message.message_id) 
        msg = await update.message.reply_text(
            "📝 <b>নতুন টাস্ক যুক্ত করা হচ্ছে...</b>\n\n"
            "প্রথমে, টাস্ক বা অ্যাসাইনমেন্টের <b>নাম</b> লিখে সেন্ড করুন:",
            parse_mode="HTML",
            reply_markup=cancel_kb
        )
    context.user_data['conv_msgs'].append(msg.message_id) 
    return TASK_NAME

async def schedule_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data['conv_msgs'].append(update.message.message_id) 
    context.user_data['task_name'] = update.message.text
    now = datetime.now(LOCAL_TZ)
    
    msg = await update.message.reply_text(
        f"✅ নাম সেভ হয়েছে: <b>{context.user_data['task_name']}</b>\n\n"
        "এবার নিচের ক্যালেন্ডার থেকে <b>ডেডলাইনের তারিখ</b> সিলেক্ট করুন:",
        parse_mode="HTML",
        reply_markup=create_calendar(now.year, now.month)
    )
    context.user_data['conv_msgs'].append(msg.message_id)
    return TASK_DATE

async def schedule_date_picker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    
    data = query.data
    if data == "IGNORE":
        return TASK_DATE
        
    if data.startswith("NAV:"):
        _, year, month = data.split(":")
        await query.edit_message_reply_markup(reply_markup=create_calendar(int(year), int(month)))
        return TASK_DATE
        
    if data.startswith("CAL:"):
        _, date_str = data.split(":")
        context.user_data['selected_date'] = date_str
        
        time_keyboard = [
            [InlineKeyboardButton("08:30 AM", callback_data="TIME:08:30"),
             InlineKeyboardButton("10:00 AM", callback_data="TIME:10:00"),
             InlineKeyboardButton("01:00 PM", callback_data="TIME:13:00")],
            [InlineKeyboardButton("02:30 PM", callback_data="TIME:14:30"),
             InlineKeyboardButton("04:00 PM", callback_data="TIME:16:00"),
             InlineKeyboardButton("05:30 PM", callback_data="TIME:17:30")],
            [InlineKeyboardButton("12:00 AM (Night)", callback_data="TIME:23:59")],
            [InlineKeyboardButton("❌ Cancel", callback_data="CANCEL_TASK")]
        ]
        
        await query.edit_message_text(
            f"📅 তারিখ সেভ হয়েছে: <b>{date_str}</b>\n\n"
            "এবার <b>সময়</b> সিলেক্ট করুন:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(time_keyboard)
        )
        return TASK_TIME

async def schedule_time_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    chat_id = update.effective_chat.id
    
    if update.callback_query:
        await update.callback_query.answer()
        time_str = update.callback_query.data.replace("TIME:", "")
        msg = update.callback_query.message
    else:
        context.user_data['conv_msgs'].append(update.message.message_id)
        time_str = update.message.text.strip()
        msg = update.message

    try:
        date_str = context.user_data['selected_date']
        target_time = LOCAL_TZ.localize(datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M"))
        
        if target_time < datetime.now(LOCAL_TZ):
            error_text = "❌ আপনি অতীতের সময় দিয়েছেন! সঠিক সময় দিন:"
            if update.callback_query:
                await msg.edit_text(error_text)
            else:
                new_msg = await msg.reply_text(error_text)
                context.user_data['conv_msgs'].append(new_msg.message_id)
            return TASK_TIME

        context.user_data['target_time'] = target_time
        
        skip_kb = [
            [InlineKeyboardButton("⏭️ স্কিপ করুন (Skip)", callback_data="SKIP_DESC")],
            [InlineKeyboardButton("❌ Cancel", callback_data="CANCEL_TASK")]
        ]
        
        success_text = (
            f"⏰ সময় সেট হয়েছে: <b>{time_str}</b>\n\n"
            "এবার এই টাস্কের কোনো <b>বিস্তারিত (Description)</b> লিখে পাঠান।\n"
            "না দিতে চাইলে স্কিপ বাটনে ক্লিক করুন।"
        )
        
        if update.callback_query:
            await msg.edit_text(text=success_text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(skip_kb))
        else:
            new_msg = await msg.reply_text(text=success_text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(skip_kb))
            context.user_data['conv_msgs'].append(new_msg.message_id)
            
        return TASK_DESC
        
    except ValueError:
        error_msg = "❌ ফরম্যাট ভুল! সঠিক সময় দিন (যেমন: 14:30)"
        if update.callback_query:
            await msg.edit_text(error_msg)
        else:
            new_msg = await msg.reply_text(error_msg)
            context.user_data['conv_msgs'].append(new_msg.message_id)
        return TASK_TIME

async def schedule_desc_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    chat_id = update.effective_chat.id
    
    if update.callback_query and update.callback_query.data == "SKIP_DESC":
        await update.callback_query.answer()
        description = None
    else:
        context.user_data['conv_msgs'].append(update.message.message_id)
        description = update.message.text

    task_name = context.user_data['task_name']
    target_time = context.user_data['target_time']

    db = get_db()
    cursor = db.cursor()
    db_time = target_time.replace(tzinfo=None)
    cursor.execute("INSERT INTO tasks (chat_id, task_name, deadline, description) VALUES (?, ?, ?, ?)",
                   (chat_id, task_name, db_time, description))
    task_id = cursor.lastrowid
    db.commit()
    cursor.close()
    db.close()

    schedule_reminder_jobs(context.job_queue, chat_id, task_id, task_name, target_time, description)
    
    final_text = (
        f"🎉 <b>টাস্ক সফলভাবে শিডিউল হয়েছে!</b>\n\n"
        f"📌 <b>ID:</b> {task_id}\n"
        f"📝 <b>নাম:</b> {task_name}\n"
        f"⏳ <b>ডেডলাইন:</b> {target_time.strftime('%I:%M %p, %b %d, %Y')}\n"
        f"📓 <b>বিস্তারিত:</b>\n<i>{description if description else 'দেওয়া হয়নি'}</i>"
    )
    
    for m_id in context.user_data.get('conv_msgs', []):
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=m_id)
        except Exception:
            pass

    await context.bot.send_message(chat_id=chat_id, text=final_text, parse_mode="HTML")
    context.user_data.clear()
    return ConversationHandler.END

async def cleanup_and_cancel(update, context, chat_id):
    """ক্যান্সেল করলে সব কনভার্সেশন মেসেজ মুছে ফেলবে এবং ক্যান্সেল মেসেজটি ১ মিনিট পর ডিলিট করবে"""
    for m_id in context.user_data.get('conv_msgs', []):
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=m_id)
        except Exception:
            pass
            
    msg = await context.bot.send_message(chat_id=chat_id, text="❌ টাস্ক যোগ করা বাতিল করা হয়েছে।")
    
    if context.job_queue:
        context.job_queue.run_once(
            auto_delete_message, 
            when=60,
            data={'chat_id': chat_id, 'message_id': msg.message_id}
        )
        
    context.user_data.clear()

async def schedule_cancel_btn(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await cleanup_and_cancel(update, context, update.effective_chat.id)
    return ConversationHandler.END

async def schedule_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cleanup_and_cancel(update, context, update.effective_chat.id)
    return ConversationHandler.END

# --- GENERAL COMMAND HANDLERS ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = [
        [
            InlineKeyboardButton("➕ Add New Task", callback_data='add_task_btn'),
            InlineKeyboardButton("📅 My Tasks", callback_data='list_tasks'),
        ],
        [
            InlineKeyboardButton("📚 Class Routine", callback_data='list_routine'),
            InlineKeyboardButton("⚙️ Help & Settings", callback_data='help_schedule'),
        ],
    ]
    msg = await update.message.reply_text(
        "👋 <b>Welcome to the University Assistant Bot!</b>\n\n"
        "আমি আপনার ক্লাস রুটিন এবং অ্যাসাইনমেন্ট ডেডলাইন ট্র্যাক করতে সাহায্য করব। "
        "নিচের বাটনগুলো ব্যবহার করে কাজ শুরু করুন:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="HTML"
    )
    
    # বটের ওয়েলকাম মেসেজটি ৬০ সেকেন্ড পর ডিলিট হয়ে যাবে
    if context.job_queue:
        context.job_queue.run_once(
            auto_delete_message,
            when=60,
            data={'chat_id': update.effective_chat.id, 'message_id': msg.message_id}
        )
        # ইউজারের "/start" কমান্ডটিও ৬০ সেকেন্ড পর ডিলিট হয়ে যাবে
        if update.message:
            context.job_queue.run_once(
                auto_delete_message,
                when=60,
                data={'chat_id': update.effective_chat.id, 'message_id': update.message.message_id}
            )

async def list_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    db = get_db()
    cursor = db.cursor()
    now_naive = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    cursor.execute("SELECT id, task_name, deadline, description FROM tasks WHERE chat_id = ? AND deadline > ? ORDER BY deadline ASC", (chat_id, now_naive))
    active_tasks = cursor.fetchall()
    cursor.close()
    db.close()

    if not active_tasks:
        await context.bot.send_message(chat_id=chat_id, text="📭 <i>No pending tasks scheduled right now.</i>", parse_mode="HTML")
        return

    response = "📋 <b>Active Deadlines</b>\n\n"
    for index, task in enumerate(active_tasks, start=1):
        time_f = task['deadline'].strftime("%I:%M %p")
        date_f = task['deadline'].strftime("%b %d, %Y")
        response += f"📌 <b>ID: {task['id']} | {task['task_name']}</b>\n     ↳ ⏳ <i>{date_f} at {time_f}</i>\n"
        if task['description']:
            response += f"     ↳ 📓 <i>{task['description'].replace(chr(10), ' | ')}</i>\n"
        response += "\n"

    await context.bot.send_message(chat_id=chat_id, text=response, parse_mode="HTML")

async def delete_task(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    parts = update.message.text.split()
    if len(parts) != 2:
        await update.message.reply_text("⚠️ <b>Usage:</b> <code>/delete [Task_ID]</code>", parse_mode="HTML")
        return
    try:
        task_id = int(parts[1])
        db = get_db()
        cursor = db.cursor()
        cursor.execute("DELETE FROM tasks WHERE id = ? AND chat_id = ?", (task_id, chat_id))
        deleted_count = cursor.rowcount
        db.commit()
        cursor.close()
        db.close()

        if deleted_count == 0:
            await update.message.reply_text("❌ Task not found or already deleted.")
            return

        for job in context.job_queue.get_jobs_by_name(f"{chat_id}_{task_id}"):
            job.schedule_removal()
        await update.message.reply_text(f"🗑️ Task <b>ID: {task_id}</b> has been deleted successfully.", parse_mode="HTML")
    except ValueError:
        await update.message.reply_text("❌ Task ID must be a number.")

async def list_routine(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    db = get_db()
    cursor = db.cursor()
    cursor.execute("SELECT id, day_of_week, class_name, start_time, room_no FROM routines WHERE chat_id = ?", (chat_id,))
    routines = cursor.fetchall()
    cursor.close()
    db.close()

    if not routines:
        await context.bot.send_message(chat_id=chat_id, text="📭 <i>আপনার রুটিনে কোনো ক্লাস নেই। /load_routine কমান্ড দিন।</i>", parse_mode="HTML")
        return

    day_order = {"Saturday": 1, "Sunday": 2, "Monday": 3, "Tuesday": 4, "Wednesday": 5, "Thursday": 6, "Friday": 7}
    routines_list = [dict(r) for r in routines]
    routines_list.sort(key=lambda x: (day_order.get(x['day_of_week'], 8), x['start_time']))

    response = "📚 <b>আপনার সম্পূর্ণ ক্লাস রুটিন:</b>\n"
    current_day = ""
    for r in routines_list:
        if r['day_of_week'] != current_day:
            current_day = r['day_of_week']
            response += f"\n📅 <b>{current_day}</b>\n"
        
        time_12h = datetime.strptime(r['start_time'], "%H:%M").strftime("%I:%M %p")
        response += f"  ▫️ {time_12h} - {r['class_name']} ({r['room_no']}) <i>[ID: {r['id']}]</i>\n"
        
    await context.bot.send_message(chat_id=chat_id, text=response, parse_mode="HTML")

async def load_fixed_routine(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    db = get_db()
    cursor = db.cursor()
    cursor.execute("DELETE FROM routines WHERE chat_id = ?", (chat_id,))
    for day, time_str, room, class_name in FIXED_ROUTINE:
        cursor.execute("INSERT INTO routines (chat_id, day_of_week, class_name, start_time, room_no) VALUES (?, ?, ?, ?, ?)", (chat_id, day, class_name, time_str, room))
    db.commit()
    cursor.close()
    db.close()
    msg = await update.message.reply_text("✅ আপনার ফিক্সড রুটিন সফলভাবে ডাটাবেসে সেভ হয়েছে! চেক করতে /list_routine দিন।")
    
    # কমান্ড এবং রিপ্লাই দুটোই ১ মিনিট পর ডিলিট হয়ে যাবে
    if context.job_queue:
        context.job_queue.run_once(auto_delete_message, when=60, data={'chat_id': chat_id, 'message_id': msg.message_id})
        if update.message:
            context.job_queue.run_once(auto_delete_message, when=60, data={'chat_id': chat_id, 'message_id': update.message.message_id})

async def button_tap(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    
    if query.data in ['IGNORE', 'SKIP_DESC', 'CANCEL_TASK'] or query.data.startswith('CAL:') or query.data.startswith('NAV:') or query.data.startswith('TIME:'):
        return

    await query.answer()

    if query.data == 'list_tasks':
        await list_tasks(update, context)
    elif query.data == 'list_routine':
        await list_routine(update, context)
    elif query.data == 'add_task_btn':
        await schedule_start_conv(update, context)
    elif query.data == 'help_schedule':
        await query.edit_message_text(
            text="📝 <b>Bot Help Menu</b>\n"
                 "━━━━━━━━━━━━━━━━━━\n\n"
                 "🔸 <b>নতুন টাস্ক অ্যাড:</b> /start দিয়ে 'Add New Task' বাটনে ক্লিক করুন।\n"
                 "🔸 <b>টাস্ক ডিলিট:</b> <code>/delete [ID]</code>\n"
                 "🔸 <b>রুটিন লোড:</b> <code>/load_routine</code>\n"
                 "🔸 <b>রুটিন থেকে ক্লাস ডিলিট:</b> <code>/delete_routine [ID]</code>",
            parse_mode="HTML"
        )

# --- STARTUP ROUTINE ---
async def post_init(application: Application) -> None:
    init_db() 
    db = get_db()
    cursor = db.cursor()
    now_naive = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    cursor.execute("SELECT id, chat_id, task_name, deadline, description FROM tasks WHERE deadline > ?", (now_naive,))
    pending_tasks = cursor.fetchall()

    for task in pending_tasks:
        target_time = LOCAL_TZ.localize(task['deadline'])
        schedule_reminder_jobs(application.job_queue, task['chat_id'], task['id'], task['task_name'], target_time, task['description'])
    cursor.close()
    db.close()

    application.job_queue.run_repeating(check_class_alerts, interval=60, first=10)
    morning_time = dtime(hour=8, minute=0, tzinfo=LOCAL_TZ)
    application.job_queue.run_daily(send_morning_summary, time=morning_time)
    
    await application.bot.set_my_commands([
        BotCommand("start", "বটের মেইন মেনু ওপেন করুন"),
        BotCommand("list", "পেন্ডিং টাস্কগুলো দেখুন"),
        BotCommand("list_routine", "পুরো সপ্তাহের ক্লাস রুটিন দেখুন"),
        BotCommand("load_routine", "ফিক্সড রুটিন ডেটাবেসে লোড করুন"),
    ])

# --- DUMMY SERVER FOR RENDER ---
def run_dummy_server():
    port = int(os.environ.get("PORT", 8000))
    server = HTTPServer(('0.0.0.0', port), SimpleHTTPRequestHandler)
    server.serve_forever()

def main() -> None:
    TOKEN = "8626960850:AAGhjWkDpS3NbVHSnDJmLulqX-j4vPuYY1E" 
    app = Application.builder().token(TOKEN).post_init(post_init).build()

    schedule_conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('schedule', schedule_start_conv),
            CallbackQueryHandler(schedule_start_conv, pattern='^add_task_btn$')
        ],
        states={
            TASK_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, schedule_name)],
            TASK_DATE: [CallbackQueryHandler(schedule_date_picker, pattern='^CAL:|^NAV:|^IGNORE$')],
            TASK_TIME: [
                CallbackQueryHandler(schedule_time_input, pattern='^TIME:'),
                MessageHandler(filters.TEXT & ~filters.COMMAND, schedule_time_input)
            ],
            TASK_DESC: [
                CallbackQueryHandler(schedule_desc_input, pattern='^SKIP_DESC$'),
                MessageHandler(filters.TEXT & ~filters.COMMAND, schedule_desc_input)
            ]
        },
        fallbacks=[
            CommandHandler('cancel', schedule_cancel),
            CallbackQueryHandler(schedule_cancel_btn, pattern='^CANCEL_TASK$')
        ],
        per_message=False,
    )

    app.add_handler(schedule_conv_handler)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_tasks))
    app.add_handler(CommandHandler("delete", delete_task))
    app.add_handler(CommandHandler("load_routine", load_fixed_routine))
    app.add_handler(CommandHandler("list_routine", list_routine))
    app.add_handler(CallbackQueryHandler(button_tap))

    Thread(target=run_dummy_server, daemon=True).start()
    app.run_polling()

if __name__ == "__main__":
    main()
