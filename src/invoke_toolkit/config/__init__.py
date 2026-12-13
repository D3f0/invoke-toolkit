"""Config class"""

# PEP 810 on Python 3.15+; the schema module still registers its converter
# hooks before exposing schema classes or decorators.
__lazy_modules__ = {"invoke_toolkit.config.schema"}

from .config import ToolkitConfig, get_config_value  # noqa: F401
from .schema import ConfigSchema, config_schema  # noqa: F401
from .registry import (  # noqa: F401
    clear_registry,
    get_all_schemas,
    get_field_type,
    get_schema,
    get_schema_info,
    register_schema,
    validate_value,
)
