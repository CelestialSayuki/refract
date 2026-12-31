"""亮度滑块才会下发到 AppleARMBacklight，见 system/macos12/dt/backlight_force_control.py；11.6 的 BrightnessControl 也查这个属性。"""
from patches.system.macos12.dt import backlight_force_control


class BacklightForceControl(backlight_force_control.BacklightForceControl):
    id = "dt.backlight_force_control"
    requires = ("dt.base",)
