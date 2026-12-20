"""Config flow for TV Deep Link."""
from __future__ import annotations

import voluptuous as vol
from homeassistant import config_entries

from .const import CONF_HOST, DOMAIN


class TvDeepLinkConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="TV Deep Link", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_HOST, default="192.168.0.43"): str,
            }),
        )
