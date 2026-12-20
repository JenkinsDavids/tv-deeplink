"""TV Deep Link: launch Netflix titles / YouTube videos via DIAL."""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv

from .const import CONF_HOST, DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    host = entry.data[CONF_HOST]
    session = async_get_clientsession(hass)

    async def _dial(app: str, payload: str) -> None:
        url = f"http://{host}:8080/ws/apps/{app}"
        async with session.post(url, data=payload.encode(),
                                headers={"Content-Type": "text/plain"},
                                timeout=10) as resp:
            _LOGGER.info("DIAL %s -> %s", app, resp.status)
            if resp.status >= 400:
                raise RuntimeError(f"TV rejected {app} launch: HTTP {resp.status}")

    async def netflix_title(call: ServiceCall) -> None:
        title_id = str(call.data["title_id"]).strip()
        await _dial("Netflix",
                    f"m=https://www.netflix.com/watch/{title_id}&source_type=4")

    async def youtube_video(call: ServiceCall) -> None:
        video_id = str(call.data["video_id"]).strip()
        await _dial("YouTube", f"v={video_id}")

    hass.services.async_register(
        DOMAIN, "netflix_title", netflix_title,
        schema=vol.Schema({vol.Required("title_id"): cv.string}))
    hass.services.async_register(
        DOMAIN, "youtube_video", youtube_video,
        schema=vol.Schema({vol.Required("video_id"): cv.string}))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.services.async_remove(DOMAIN, "netflix_title")
    hass.services.async_remove(DOMAIN, "youtube_video")
    return True
