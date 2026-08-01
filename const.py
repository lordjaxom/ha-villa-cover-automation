"""const"""
DOMAIN = "villa_cover_automation"

CONF_NAME = "name"
CONF_WEATHER_ENTITY = "weather_entity"
CONF_WORKDAY_ENTITY = "workday_entity"
CONF_OPEN_TIME_ENTITY = "open_time_entity"
CONF_CLOSE_TIME_ENTITY = "close_time_entity"
CONF_COVERS_YAML = "covers_yaml"
CONF_SUN_ENTITY = "sun_entity"
CONF_SUN_PROTECTION_ENTITY = "sun_protection_entity"
CONF_SUN_ELEVATION_THRESHOLD = "sun_elevation_threshold"

DEFAULT_NAME = "Villa Cover Automation"
DEFAULT_SUN_ENTITY = "sun.sun"
DEFAULT_SUN_ELEVATION_THRESHOLD = 8.0

SERVICE_OPEN_ALL = "open_all"
SERVICE_CLOSE_ALL = "close_all"
SERVICE_BUTTON_EVENT = "button_event"

ATTR_COVER_ENTITY = "cover_entity"
ATTR_DIRECTION = "direction"
ATTR_EVENT_TYPE = "event_type"

BUTTON_EVENT_BTN_UP = "btn_up"
BUTTON_EVENT_BTN_DOWN = "btn_down"
BUTTON_EVENT_SINGLE_PUSH = "single_push"
BUTTON_EVENT_DOUBLE_PUSH = "double_push"
BUTTON_EVENT_TRIPLE_PUSH = "triple_push"
BUTTON_EVENT_LONG_PUSH = "long_push"

DIRECTION_UP = "up"
DIRECTION_DOWN = "down"

POSITION_TOLERANCE = 3
COVER_DELAY_SECONDS = 5
