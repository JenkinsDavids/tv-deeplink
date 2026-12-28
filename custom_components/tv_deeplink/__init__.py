"""TV Deep Link: launch Netflix titles / YouTube videos on a Samsung TV."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import ssl

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv

from .const import CONF_HOST, DOMAIN

_LOGGER = logging.getLogger(__name__)
NETFLIX_APP_ID = "11101200001"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    host = entry.data[CONF_HOST]
    session = async_get_clientsession(hass)

    async def _dial(app: str, payload: str, singular: bool = False) -> dict:
        url = f"http://{host}:8080/ws/{'app' if singular else 'apps'}/{app}"
        async with session.post(url, data=payload.encode(),
                                headers={"Content-Type": "text/plain"},
                                timeout=10) as resp:
            body = await resp.text()
            _LOGGER.warning("DIAL %s -> %s headers=%s body=%s", app, resp.status,
                            dict(resp.headers), body[:500])
            if resp.status >= 400:
                raise RuntimeError(f"TV rejected {app} launch: HTTP {resp.status}")
            return {"status": resp.status, "headers": dict(resp.headers),
                    "body": body[:1000]}

    async def _ws_deep_link(app_id: str, meta_tag: str) -> None:
        name = base64.b64encode(b"TVDeepLink").decode()
        token = entry.data.get("token", "")
        url = (f"wss://{host}:8002/api/v2/channels/samsung.remote.control"
               f"?name={name}" + (f"&token={token}" if token else ""))
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        async with session.ws_connect(url, ssl=ctx, timeout=15) as ws:
            # First message carries pairing token (TV may prompt to allow).
            msg = await ws.receive_json(timeout=20)
            _LOGGER.info("TV WS connect: %s", msg.get("event"))
            new_token = (msg.get("data") or {}).get("token")
            if new_token and new_token != token:
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, "token": new_token})
            await ws.send_json({
                "method": "ms.channel.emit",
                "params": {
                    "event": "ed.apps.launch",
                    "to": "host",
                    "data": {
                        "action_type": "DEEP_LINK",
                        "appId": app_id,
                        "metaTag": meta_tag,
                    },
                },
            })
            await ws.close()

    async def netflix_title(call: ServiceCall) -> ServiceResponse:
        title_id = str(call.data["title_id"]).strip()
        # Older Tizen Netflix honours metaTag over the remote websocket;
        # DIAL alone only opens the app on this TV.
        meta = call.data.get("meta")
        if meta:
            await _ws_deep_link(NETFLIX_APP_ID, meta)
            return {"meta": meta}
        # Netflix DIAL payload is m=<watch URL>&source_type=4, NOT v=<id>
        # (that's YouTube). v= only opened the app on this TV (Dec 2026).
        # Same protocol Netflix co-developed for Chromecast; confirmed
        # pattern in Hybirdss/smartest-tv DIAL driver, 2026.
        result = await _dial(
            "Netflix",
            f"m=https://www.netflix.com/watch/{title_id}&source_type=4",
            singular=True)
        return {"dial": result["status"]}

    async def _ws_key(key: str) -> None:
        name = base64.b64encode(b"TVDeepLink").decode()
        token = entry.data.get("token")
        url = (f"wss://{host}:8002/api/v2/channels/samsung.remote.control"
               f"?name={name}" + (f"&token={token}" if token else ""))
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        async with session.ws_connect(url, ssl=ctx, timeout=15) as ws:
            await ws.receive_json(timeout=20)
            await ws.send_json({
                "method": "ms.remote.control",
                "params": {"Cmd": "Click", "DataOfCmd": key,
                           "Option": "false", "TypeOfRemote": "SendRemoteKey"},
            })
            await ws.close()

    async def youtube_video(call: ServiceCall) -> None:
        video_id = str(call.data["video_id"]).strip()
        # Optional playlist: v=<id>&list=<id> should queue the rest
        # (anonymous TLGG lists from watch_videos included). Untested on
        # this TV until 27 Dec 2026 evening.
        playlist_id = str(call.data.get("playlist_id", "")).strip()
        payload = f"v={video_id}" + (f"&list={playlist_id}" if playlist_id else "")
        await _dial("YouTube", payload)
        # YouTube shows a sign-in prompt first; OK dismisses it and the
        # requested video then plays (verified 20 Dec 2026). From a cold
        # TV wake the prompt takes a while to appear (27 Dec 2026 arrival:
        # single OK at 5s missed, prompt still up; David: leave it about
        # a minute). Press OK at 20s, 40s and 60s; extra OKs on a
        # playing video only flash the controls.
        for delay in (20, 20, 20):
            await asyncio.sleep(delay)
            try:
                await _ws_key("KEY_ENTER")
            except Exception as err:  # keep trying; TV may still be waking
                _LOGGER.warning("YouTube OK press failed: %s", err)

    async def eden_query(call: ServiceCall) -> ServiceResponse:
        try:
            return await _eden_query_inner()
        except Exception as err:
            import traceback
            return {"error": repr(err), "trace": traceback.format_exc()[-3000:]}

    async def _eden_query_inner() -> ServiceResponse:
        """Query ed.edenApp.get / ed.installedApp.get; return Netflix slice."""
        name = base64.b64encode(b"TVDeepLink").decode()
        token = entry.data.get("token", "")
        url = (f"wss://{host}:8002/api/v2/channels/samsung.remote.control"
               f"?name={name}" + (f"&token={token}" if token else ""))
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        messages = []
        async with session.ws_connect(url, ssl=ctx, timeout=15) as ws:
            await ws.receive_json(timeout=20)
            for event in ("ed.edenApp.get", "ed.installedApp.get"):
                await ws.send_json({"method": "ms.channel.emit", "params": {
                    "event": event, "to": "host", "data": ""}})
            loop = asyncio.get_event_loop()
            deadline = loop.time() + 10
            while loop.time() < deadline and len(messages) < 10:
                try:
                    msg = await ws.receive_json(
                        timeout=max(1, deadline - loop.time()))
                except Exception:
                    break
                messages.append(msg)
        summary = []
        for msg in messages:
            data = msg.get("data") or {}
            apps = data.get("data") if isinstance(data, dict) else None
            entry_sum = {"event": msg.get("event"),
                         "keys": list(msg.keys()),
                         "data_keys": list(data.keys()) if isinstance(data, dict) else type(data).__name__}
            if isinstance(apps, list):
                entry_sum["app_count"] = len(apps)
                entry_sum["app_names"] = [a.get("name") for a in apps if isinstance(a, dict)][:60]
                entry_sum["netflix"] = [a for a in apps if isinstance(a, dict)
                                        and "netflix" in str(a.get("name", "")).lower()]
            else:
                entry_sum["raw"] = str(msg)[:2000]
            summary.append(entry_sum)
        _LOGGER.warning("Eden query summary: %s", json.dumps(summary)[:4000])
        return {"messages": summary}

    async def app_launch(call: ServiceCall) -> ServiceResponse:
        await _ws_deep_link(str(call.data["app_id"]), str(call.data.get("meta", "")))
        return {"app_id": str(call.data["app_id"]), "meta": str(call.data.get("meta", ""))}

    hass.services.async_register(
        DOMAIN, "eden_query", eden_query,
        schema=vol.Schema({}), supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, "app_launch", app_launch,
        schema=vol.Schema({vol.Required("app_id"): cv.string,
                           vol.Optional("meta"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, "netflix_title", netflix_title,
        schema=vol.Schema({vol.Required("title_id"): cv.string,
                           vol.Optional("meta"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, "youtube_video", youtube_video,
        schema=vol.Schema({vol.Required("video_id"): cv.string,
                           vol.Optional("playlist_id"): cv.string}))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.services.async_remove(DOMAIN, "netflix_title")
    hass.services.async_remove(DOMAIN, "youtube_video")
    hass.services.async_remove(DOMAIN, "eden_query")
    hass.services.async_remove(DOMAIN, "app_launch")
    return True
