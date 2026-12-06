import asyncio
import logging
import random
from collections import defaultdict, deque

from telethon import TelegramClient, errors, events
from telethon.sessions import StringSession

import config

log = logging.getLogger("userbots")


class UserBots:
    def __init__(self, storage, gemini, notify):
        self.storage = storage
        self.gemini = gemini
        self.notify = notify
        self.clients = {}
        self.enabled = {}
        self.history = defaultdict(lambda: deque(maxlen=config.HISTORY_TURNS * 2))
        self.locks = defaultdict(asyncio.Lock)

    def new_client(self, session: str = ""):
        return TelegramClient(
            StringSession(session),
            config.API_ID,
            config.API_HASH,
            device_model="Samsung Galaxy S23",
            system_version="Android 13",
        )

    async def start_all(self):
        for acc in await self.storage.accounts():
            phone = acc["phone"]
            try:
                client = self.new_client(acc["session"])
                await client.connect()
                if not await client.is_user_authorized():
                    await client.disconnect()
                    await self.notify(f"⚠️ {phone} এর সেশন এক্সপায়ার হয়েছে। অ্যাকাউন্টটা ডিলিট করে আবার অ্যাড করুন।")
                    continue
                self.attach(phone, client, bool(acc.get("enabled", 1)))
                log.info("Started %s", phone)
            except Exception as e:
                log.error("Failed to start %s: %s", phone, e)
                await self.notify(f"❌ {phone} চালু হয়নি: {str(e)[:120]}")

    def attach(self, phone, client, enabled=True):
        self.clients[phone] = client
        self.enabled[phone] = enabled

        async def handler(event):
            await self._on_message(phone, event)

        client.add_event_handler(handler, events.NewMessage(incoming=True))

    async def _on_message(self, phone, event):
        try:
            if not self.enabled.get(phone) or not event.is_private or event.out:
                return
            text = (event.raw_text or "").strip()
            if not text or event.sender_id == 777000:
                return
            sender = await event.get_sender()
            if not sender or getattr(sender, "bot", False) or getattr(sender, "is_self", False):
                return

            key = (phone, event.chat_id)
            async with self.locks[key]:
                await asyncio.sleep(random.uniform(1.0, 2.5))
                try:
                    await event.mark_read()
                except Exception:
                    pass
                async with event.client.action(event.chat_id, "typing"):
                    answer = await self.gemini.reply(list(self.history[key]), text[:3000])
                if not answer:
                    return
                await event.reply(answer[:4000])
                self.history[key].append(("user", text[:3000]))
                self.history[key].append(("model", answer[:4000]))
        except errors.FloodWaitError as e:
            log.warning("%s flood wait %ss", phone, e.seconds)
            await asyncio.sleep(min(e.seconds, 60))
        except (errors.AuthKeyUnregisteredError, errors.UserDeactivatedError, errors.SessionRevokedError):
            self.enabled[phone] = False
            await self.notify(f"⚠️ {phone} লগআউট/ব্যান হয়ে গেছে। অ্যাকাউন্টটা আবার অ্যাড করুন।")
        except Exception as e:
            log.error("%s handler error: %s", phone, e)

    async def set_enabled(self, phone, value: bool):
        self.enabled[phone] = value
        await self.storage.set_enabled(phone, value)

    async def remove(self, phone, logout=False):
        client = self.clients.pop(phone, None)
        self.enabled.pop(phone, None)
        if client:
            try:
                if logout:
                    await client.log_out()
                else:
                    await client.disconnect()
            except Exception:
                pass
