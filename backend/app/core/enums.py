from enum import IntEnum, StrEnum


class AlertLevel(IntEnum):
    NORMAL = 0
    WATCH = 1
    WARNING = 2
    DANGER = 3


class CommandAction(StrEnum):
    LED_ON = "led_on"
    LED_OFF = "led_off"
    LED_BLINK = "led_blink"
    BUZZER_BEEP = "buzzer_beep"
    BUZZER_STOP = "buzzer_stop"
