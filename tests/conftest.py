"""Minimal Home Assistant config-validation import surface for unit tests."""

import sys
from types import ModuleType


homeassistant = sys.modules.setdefault("homeassistant", ModuleType("homeassistant"))
helpers = sys.modules.setdefault("homeassistant.helpers", ModuleType("homeassistant.helpers"))
config_validation = ModuleType("homeassistant.helpers.config_validation")


def _config_entry_only_config_schema(domain):
    return ("entry_only", domain)


config_validation.config_entry_only_config_schema = _config_entry_only_config_schema
helpers.config_validation = config_validation
homeassistant.helpers = helpers
sys.modules.setdefault("homeassistant.helpers.config_validation", config_validation)
