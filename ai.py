import logging
import re

from google import genai
from google.genai import types

import config

log = logging.getLogger("ai")


def detect_language(text: str) -> str:
    bn = len(re.findall(r"[\u0980-\u09FF]", text))
    hi = len(re.findall(r"[\u0900-\u097F]", text))
    if bn and bn >= hi:
        return "Bengali (বাংলা), written in Bengali script"
    if hi:
        return "Hindi (हिन्दी), written in Devanagari script"
    return (
        "the same language and script as the user's message "
        "(English; or romanized Hindi/Bengali if that is what they wrote)"
    )


class Gemini:
    def __init__(self, storage):
        self.storage = storage
        self._i = 0
        self._clients = {}

    async def all_keys(self):
        keys = list(config.GEMINI_KEYS)
        for _, k in await self.storage.keys():
            if k not in keys:
                keys.append(k)
        return keys

    def _client(self, key):
        if key not in self._clients:
            self._clients[key] = genai.Client(api_key=key)
        return self._clients[key]

    async def _generate(self, key, contents, system):
        resp = await self._client(key).aio.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system, temperature=0.8, max_output_tokens=1024
            ),
        )
        return (resp.text or "").strip()

    async def reply(self, history, text):
        keys = await self.all_keys()
        if not keys:
            log.warning("No Gemini API keys configured")
            return None
        system = config.SYSTEM_PROMPT + f"\nReply ONLY in: {detect_language(text)}."
        contents = [
            types.Content(role=r, parts=[types.Part.from_text(text=t)])
            for r, t in history
        ]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
        for n in range(len(keys)):
            idx = (self._i + n) % len(keys)
            try:
                out = await self._generate(keys[idx], contents, system)
                if out:
                    self._i = (idx + 1) % len(keys)
                    return out
            except Exception as e:  # quota / invalid key -> try next key
                log.warning("Gemini key #%s failed: %s", idx, str(e)[:150])
        return None

    async def check(self, key):
        try:
            contents = [types.Content(role="user", parts=[types.Part.from_text(text="Say OK")])]
            return bool(await self._generate(key, contents, "Reply with one word."))
        except Exception as e:
            log.info("Key check failed: %s", str(e)[:150])
            return False
