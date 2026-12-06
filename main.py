import asyncio
import html
import logging
import re

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web
from telethon import errors

import config
from ai import Gemini
from storage import get_storage
from userbots import UserBots

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("panel")


class AddAcc(StatesGroup):
    phone = State()
    code = State()
    password = State()


class AddKey(StatesGroup):
    key = State()


def esc(s):
    return html.escape(str(s))


def mask(k):
    return "…" + k[-4:]


def normalize_phone(raw: str):
    d = re.sub(r"\D", "", raw or "")
    if len(d) == 10 and d[0] in "6789":
        return "+91" + d, "🇮🇳 India"
    if len(d) == 12 and d.startswith("91") and d[2] in "6789":
        return "+" + d, "🇮🇳 India"
    if len(d) == 11 and d.startswith("01"):
        return "+880" + d[1:], "🇧🇩 Bangladesh"
    if len(d) == 10 and d.startswith("1"):
        return "+880" + d, "🇧🇩 Bangladesh"
    if len(d) == 13 and d.startswith("8801"):
        return "+" + d, "🇧🇩 Bangladesh"
    return None


def main_kb():
    b = InlineKeyboardBuilder()
    b.button(text="➕ Add Account", callback_data="acc:add")
    b.button(text="👁 View Accounts", callback_data="acc:view")
    b.button(text="🗑 Delete Account", callback_data="acc:del")
    b.button(text="🔑 Gemini Keys", callback_data="key:menu")
    b.button(text="📊 Status", callback_data="status")
    b.adjust(1, 2, 2)
    return b.as_markup()


def cancel_kb():
    b = InlineKeyboardBuilder()
    b.button(text="✖️ Cancel", callback_data="home")
    return b.as_markup()


def back_kb(target="home"):
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ Back", callback_data=target)
    return b.as_markup()


HOME = (
    "🤖 <b>AI Auto-Reply Manager</b>\n\n"
    "অ্যাকাউন্ট অ্যাড করুন — তারপর যে-ই মেসেজ দিক, Gemini AI "
    "তার ভাষাতেই (বাংলা / हिन्दी / English) Reply দিবে।"
)


def build_routers(storage, gemini, users: UserBots):
    admin, deny = Router(), Router()
    admin.message.filter(F.from_user.id == config.ADMIN_ID)
    admin.callback_query.filter(F.from_user.id == config.ADMIN_ID)
    pending = {}

    async def show(target, text, kb=None):
        if isinstance(target, CallbackQuery):
            try:
                await target.message.edit_text(text, reply_markup=kb)
            except TelegramBadRequest:
                await target.message.answer(text, reply_markup=kb)
            await target.answer()
        else:
            await target.answer(text, reply_markup=kb)

    async def drop_pending(uid):
        p = pending.pop(uid, None)
        if p:
            try:
                await p["client"].disconnect()
            except Exception:
                pass

    # ---------- home ----------
    @admin.message(CommandStart())
    @admin.message(Command("cancel"))
    async def start(m: Message, state: FSMContext):
        await state.clear()
        await drop_pending(m.from_user.id)
        await show(m, HOME, main_kb())

    @admin.callback_query(F.data == "home")
    async def home(c: CallbackQuery, state: FSMContext):
        await state.clear()
        await drop_pending(c.from_user.id)
        await show(c, HOME, main_kb())

    @admin.callback_query(F.data == "status")
    async def status(c: CallbackQuery):
        accs = await storage.accounts()
        active = sum(1 for a in accs if users.enabled.get(a["phone"]))
        keys = len(await gemini.all_keys())
        text = (
            "📊 <b>Status</b>\n\n"
            f"👤 Accounts: <b>{len(accs)}</b> (active: {active})\n"
            f"🔑 Gemini keys: <b>{keys}</b>\n"
            f"🧠 Model: <code>{esc(config.GEMINI_MODEL)}</code>"
        )
        await show(c, text, back_kb())

    # ---------- add account ----------
    @admin.callback_query(F.data == "acc:add")
    async def acc_add(c: CallbackQuery, state: FSMContext):
        await state.set_state(AddAcc.phone)
        await show(
            c,
            "📱 <b>নাম্বার দিন</b>\n\n🇮🇳 India: <code>9876543210</code> বা <code>+919876543210</code>\n"
            "🇧🇩 Bangladesh: <code>01712345678</code> বা <code>+8801712345678</code>",
            cancel_kb(),
        )

    @admin.message(AddAcc.phone)
    async def got_phone(m: Message, state: FSMContext):
        norm = normalize_phone(m.text)
        if not norm:
            return await m.answer("❌ নাম্বারটা ঠিক নেই। India বা Bangladesh নাম্বার দিন।", reply_markup=cancel_kb())
        phone, country = norm
        if await storage.account(phone):
            return await m.answer("⚠️ এই অ্যাকাউন্ট আগেই অ্যাড করা আছে। আগে ডিলিট করুন।", reply_markup=cancel_kb())
        await drop_pending(m.from_user.id)
        client = users.new_client()
        try:
            await client.connect()
            sent = await client.send_code_request(phone)
        except errors.FloodWaitError as e:
            await client.disconnect()
            return await m.answer(f"⏳ Telegram {e.seconds} সেকেন্ড অপেক্ষা করতে বলেছে। পরে চেষ্টা করুন।", reply_markup=cancel_kb())
        except (errors.PhoneNumberInvalidError, errors.PhoneNumberBannedError):
            await client.disconnect()
            return await m.answer("❌ নাম্বারটা ইনভ্যালিড বা ব্যান।", reply_markup=cancel_kb())
        except Exception as e:
            await client.disconnect()
            log.error("send_code failed: %s", e)
            return await m.answer(f"❌ কোড পাঠানো যায়নি: {esc(str(e)[:150])}\n\nAPI_ID / API_HASH ঠিক আছে কিনা দেখুন।", reply_markup=cancel_kb())
        pending[m.from_user.id] = {"client": client, "phone": phone, "hash": sent.phone_code_hash}
        await state.set_state(AddAcc.code)
        await m.answer(
            f"✅ {country} <code>{esc(phone)}</code>\n\n"
            "📩 ওই অ্যাকাউন্টের Telegram অ্যাপে (বা SMS-এ) কোড গেছে।\n"
            "কোডটা <b>স্পেস দিয়ে</b> লিখুন, যেমন: <code>1 2 3 4 5</code>\n"
            "<i>(সরাসরি 12345 লিখলে Telegram কোড বাতিল করে দিতে পারে)</i>",
            reply_markup=cancel_kb(),
        )

    async def finish_login(m: Message, state: FSMContext):
        p = pending.pop(m.from_user.id)
        client, phone = p["client"], p["phone"]
        me = await client.get_me()
        name = " ".join(x for x in [me.first_name, me.last_name] if x) or phone
        await storage.add_account(phone, client.session.save(), name)
        await users.remove(phone)
        users.attach(phone, client, True)
        await state.clear()
        await m.answer(
            f"🎉 <b>লগইন সফল!</b>\n\n👤 {esc(name)}\n📱 <code>{esc(phone)}</code>\n\n"
            "এখন থেকে এই অ্যাকাউন্টে মেসেজ এলেই AI Reply দিবে।",
            reply_markup=main_kb(),
        )

    @admin.message(AddAcc.code)
    async def got_code(m: Message, state: FSMContext):
        p = pending.get(m.from_user.id)
        if not p:
            await state.clear()
            return await m.answer("সেশন শেষ। /start দিন।")
        code = re.sub(r"\D", "", m.text or "")
        if not code:
            return await m.answer("কোডটা সংখ্যায় লিখুন (স্পেস দিয়ে)।", reply_markup=cancel_kb())
        try:
            await p["client"].sign_in(phone=p["phone"], code=code, phone_code_hash=p["hash"])
        except errors.SessionPasswordNeededError:
            await state.set_state(AddAcc.password)
            return await m.answer("🔐 এই অ্যাকাউন্টে 2-Step Verification চালু আছে। পাসওয়ার্ড দিন:", reply_markup=cancel_kb())
        except errors.PhoneCodeInvalidError:
            return await m.answer("❌ কোড ভুল। আবার দিন।", reply_markup=cancel_kb())
        except errors.PhoneCodeExpiredError:
            await drop_pending(m.from_user.id)
            await state.clear()
            return await m.answer("⌛ কোড এক্সপায়ার। আবার Add Account দিন।", reply_markup=main_kb())
        except Exception as e:
            return await m.answer(f"❌ {esc(str(e)[:150])}", reply_markup=cancel_kb())
        await finish_login(m, state)

    @admin.message(AddAcc.password)
    async def got_password(m: Message, state: FSMContext):
        p = pending.get(m.from_user.id)
        if not p:
            await state.clear()
            return await m.answer("সেশন শেষ। /start দিন।")
        try:
            await m.delete()
        except Exception:
            pass
        try:
            await p["client"].sign_in(password=m.text)
        except errors.PasswordHashInvalidError:
            return await m.answer("❌ পাসওয়ার্ড ভুল। আবার দিন।", reply_markup=cancel_kb())
        except Exception as e:
            return await m.answer(f"❌ {esc(str(e)[:150])}", reply_markup=cancel_kb())
        await finish_login(m, state)

    # ---------- view / delete ----------
    async def list_accounts(c: CallbackQuery, mode: str):
        accs = await storage.accounts()
        if not accs:
            return await show(c, "কোনো অ্যাকাউন্ট নেই।", back_kb())
        b = InlineKeyboardBuilder()
        for a in accs:
            icon = "🟢" if users.enabled.get(a["phone"]) else "⏸"
            cb = f"acc:open:{a['phone']}" if mode == "view" else f"acc:ask:{a['phone']}"
            b.button(text=f"{icon} {a['phone']} · {a.get('name') or ''}"[:60], callback_data=cb)
        b.button(text="⬅️ Back", callback_data="home")
        b.adjust(1)
        title = "👁 <b>Accounts</b>" if mode == "view" else "🗑 <b>কোনটা ডিলিট করবেন?</b>"
        await show(c, title, b.as_markup())

    @admin.callback_query(F.data == "acc:view")
    async def acc_view(c: CallbackQuery):
        await list_accounts(c, "view")

    @admin.callback_query(F.data == "acc:del")
    async def acc_del(c: CallbackQuery):
        await list_accounts(c, "del")

    @admin.callback_query(F.data.startswith("acc:open:"))
    async def acc_open(c: CallbackQuery):
        phone = c.data.split(":", 2)[2]
        a = await storage.account(phone)
        if not a:
            return await show(c, "অ্যাকাউন্ট পাওয়া যায়নি।", back_kb("acc:view"))
        on = users.enabled.get(phone)
        b = InlineKeyboardBuilder()
        b.button(text="⏸ Pause" if on else "▶️ Resume", callback_data=f"acc:tog:{phone}")
        b.button(text="🗑 Delete", callback_data=f"acc:ask:{phone}")
        b.button(text="⬅️ Back", callback_data="acc:view")
        b.adjust(2, 1)
        await show(
            c,
            f"👤 <b>{esc(a.get('name'))}</b>\n📱 <code>{esc(phone)}</code>\n"
            f"Status: {'🟢 Auto-reply ON' if on else '⏸ Paused'}",
            b.as_markup(),
        )

    @admin.callback_query(F.data.startswith("acc:tog:"))
    async def acc_toggle(c: CallbackQuery):
        phone = c.data.split(":", 2)[2]
        await users.set_enabled(phone, not users.enabled.get(phone))
        c.data = f"acc:open:{phone}"
        await acc_open(c)

    @admin.callback_query(F.data.startswith("acc:ask:"))
    async def acc_ask(c: CallbackQuery):
        phone = c.data.split(":", 2)[2]
        b = InlineKeyboardBuilder()
        b.button(text="✅ হ্যাঁ, ডিলিট", callback_data=f"acc:yes:{phone}")
        b.button(text="❌ না", callback_data="home")
        await show(c, f"⚠️ <code>{esc(phone)}</code> ডিলিট করবেন? সেশনও লগআউট হবে।", b.as_markup())

    @admin.callback_query(F.data.startswith("acc:yes:"))
    async def acc_yes(c: CallbackQuery):
        phone = c.data.split(":", 2)[2]
        await users.remove(phone, logout=True)
        await storage.delete_account(phone)
        await show(c, f"🗑 <code>{esc(phone)}</code> ডিলিট হয়েছে।", main_kb())

    # ---------- gemini keys ----------
    @admin.callback_query(F.data == "key:menu")
    async def key_menu(c: CallbackQuery, state: FSMContext):
        await state.clear()
        stored = await storage.keys()
        lines = [f"• <code>{mask(k)}</code> (env)" for k in config.GEMINI_KEYS]
        lines += [f"• <code>{mask(k)}</code>" for _, k in stored]
        b = InlineKeyboardBuilder()
        for kid, k in stored:
            b.button(text=f"🗑 {mask(k)}", callback_data=f"key:del:{kid}")
        b.button(text="➕ Add Key", callback_data="key:add")
        b.button(text="⬅️ Back", callback_data="home")
        b.adjust(1)
        await show(
            c,
            "🔑 <b>Gemini API Keys</b>\n(একটা শেষ হলে অটো পরেরটা ব্যবহার হবে)\n\n"
            + ("\n".join(lines) if lines else "কোনো key নেই।"),
            b.as_markup(),
        )

    @admin.callback_query(F.data == "key:add")
    async def key_add(c: CallbackQuery, state: FSMContext):
        await state.set_state(AddKey.key)
        await show(c, "🔑 Gemini API key পাঠান (একটা বা একাধিক, নতুন লাইনে):", cancel_kb())

    @admin.message(AddKey.key)
    async def got_key(m: Message, state: FSMContext):
        try:
            await m.delete()
        except Exception:
            pass
        keys = [k.strip() for k in re.split(r"[\s,]+", m.text or "") if k.strip()]
        ok_n, bad_n = 0, 0
        for k in keys:
            if await gemini.check(k):
                await storage.add_key(k)
                ok_n += 1
            else:
                bad_n += 1
        await state.clear()
        await m.answer(f"✅ যোগ হয়েছে: {ok_n}\n❌ ইনভ্যালিড/কাজ করছে না: {bad_n}", reply_markup=main_kb())

    @admin.callback_query(F.data.startswith("key:del:"))
    async def key_del(c: CallbackQuery, state: FSMContext):
        await storage.delete_key(c.data.split(":", 2)[2])
        await key_menu(c, state)

    # ---------- everyone else ----------
    @deny.message()
    async def deny_msg(m: Message):
        await m.answer("⛔ এই বট শুধু অ্যাডমিনের জন্য।")

    @deny.callback_query()
    async def deny_cb(c: CallbackQuery):
        await c.answer("⛔ Not allowed", show_alert=True)

    return admin, deny


async def start_health_server():
    async def ok(_):
        return web.Response(text="ok")

    app = web.Application()
    app.add_routes([web.get("/", ok), web.get("/health", ok)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()


async def main():
    if not (config.BOT_TOKEN and config.API_ID and config.API_HASH):
        raise SystemExit("BOT_TOKEN, API_ID এবং API_HASH সেট করুন।")
    storage = get_storage()
    gemini = Gemini(storage)
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))

    async def notify(text):
        try:
            await bot.send_message(config.ADMIN_ID, text)
        except Exception:
            pass

    users = UserBots(storage, gemini, notify)
    dp = Dispatcher(storage=MemoryStorage())
    admin, deny = build_routers(storage, gemini, users)
    dp.include_router(admin)
    dp.include_router(deny)

    await start_health_server()
    await users.start_all()
    await bot.delete_webhook(drop_pending_updates=True)
    await notify("✅ Bot চালু হয়েছে। /start দিন।")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
