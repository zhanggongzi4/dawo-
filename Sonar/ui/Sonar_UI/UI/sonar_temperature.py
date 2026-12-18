"""NTC 下拉，与 ADC 参考同源。B 值按实际探头规格修改。"""
from math import log
from dataclasses import replace

BETA_K = 3950.0
R25 = 10000.0
PULLUP = 4700.0


def temperature_c(adc):
    if adc is None or not 2 < adc < 4093:
        return None
    resistance = PULLUP * adc / (4095 - adc)
    t = 1 / (1 / 298.15 + log(resistance / R25) / BETA_K) - 273.15
    return t if 0 <= t <= 50 else None


def freshwater_speed(t):
    # NPL, Bilaniuk & Wong 112 点公式，常压纯水，m/s
    return 1402.38742 + t*(5.03821344 + t*(-.0580539349 + t*(
        .000332000870 + t*(-1.445379e-6 + t*2.99402365e-9))))


def compensate(settings, frame):
    t = temperature_c(frame.ntc_adc)
    if t is None:
        return settings
    return replace(settings, sound_speed=freshwater_speed(t))
