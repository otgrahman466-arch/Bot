import hashlib
import os
import sqlite3
import time

import config


def key_id(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:8]


class SQLiteStorage:
    def __init__(self):
        os.makedirs(config.DATA_DIR, exist_ok=True)
        self.db = sqlite3.connect(
            os.path.join(config.DATA_DIR, "bot.db"), check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            create table if not exists accounts(
                phone text primary key, session text, name text,
                enabled integer default 1, added real);
            create table if not exists keys(id text primary key, key text);
            """
        )
        self.db.commit()

    async def add_account(self, phone, session, name):
        self.db.execute(
            "insert or replace into accounts values(?,?,?,1,?)",
            (phone, session, name, time.time()),
        )
        self.db.commit()

    async def accounts(self):
        rows = self.db.execute("select * from accounts order by added").fetchall()
        return [dict(r) for r in rows]

    async def account(self, phone):
        r = self.db.execute("select * from accounts where phone=?", (phone,)).fetchone()
        return dict(r) if r else None

    async def delete_account(self, phone):
        self.db.execute("delete from accounts where phone=?", (phone,))
        self.db.commit()

    async def set_enabled(self, phone, value: bool):
        self.db.execute(
            "update accounts set enabled=? where phone=?", (1 if value else 0, phone)
        )
        self.db.commit()

    async def add_key(self, key):
        self.db.execute("insert or replace into keys values(?,?)", (key_id(key), key))
        self.db.commit()

    async def keys(self):
        return [(r["id"], r["key"]) for r in self.db.execute("select * from keys")]

    async def delete_key(self, kid):
        self.db.execute("delete from keys where id=?", (kid,))
        self.db.commit()


class MongoStorage:
    def __init__(self, uri):
        from motor.motor_asyncio import AsyncIOMotorClient

        db = AsyncIOMotorClient(uri)["tg_ai_bot"]
        self.acc = db["accounts"]
        self.kc = db["keys"]

    async def add_account(self, phone, session, name):
        await self.acc.replace_one(
            {"_id": phone},
            {"_id": phone, "phone": phone, "session": session, "name": name,
             "enabled": 1, "added": time.time()},
            upsert=True,
        )

    async def accounts(self):
        return [d async for d in self.acc.find({}).sort("added", 1)]

    async def account(self, phone):
        return await self.acc.find_one({"_id": phone})

    async def delete_account(self, phone):
        await self.acc.delete_one({"_id": phone})

    async def set_enabled(self, phone, value: bool):
        await self.acc.update_one({"_id": phone}, {"$set": {"enabled": 1 if value else 0}})

    async def add_key(self, key):
        await self.kc.replace_one({"_id": key_id(key)}, {"_id": key_id(key), "key": key}, upsert=True)

    async def keys(self):
        return [(d["_id"], d["key"]) async for d in self.kc.find({})]

    async def delete_key(self, kid):
        await self.kc.delete_one({"_id": kid})


def get_storage():
    if config.MONGO_URI:
        return MongoStorage(config.MONGO_URI)
    return SQLiteStorage()
