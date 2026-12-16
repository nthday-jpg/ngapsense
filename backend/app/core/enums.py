from enum import StrEnum


class AlertLevel(StrEnum):
    NORMAL = "normal"
    WATCH = "watch"
    WARNING = "warning"
    DANGER = "danger"


class CommandAction(StrEnum):
    LED_ON = "led_on"
    LED_OFF = "led_off"
    LED_BLINK = "led_blink"
    BUZZER_BEEP = "buzzer_beep"
    BUZZER_STOP = "buzzer_stop"


class CommandResult(StrEnum):
    SUCCESS = "success"
    ERROR = "error"
    TIMEOUT = "timeout"
