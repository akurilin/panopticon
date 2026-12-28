from __future__ import annotations

from pathlib import Path
from typing import Callable

import AppKit
import Foundation
import objc

from panopticon.policy import SNOOZE_MINUTES

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

THEMES = {
    "alert": {
        "bg": (0.14, 0.07, 0.09, 0.96),          # deep obsidian-crimson
        "border": (0.97, 0.45, 0.22, 0.85),      # warm ember-orange border
        "accent": (0.97, 0.42, 0.18, 1.0),       # bold left accent bar
        "badge_fg": (1.0, 0.65, 0.42, 1.0),
        "title_fg": (1.0, 0.96, 0.94, 1.0),
        "body_fg": (0.93, 0.89, 0.89, 0.95),
        "btn_bg": (1.0, 1.0, 1.0, 0.12),
        "btn_fg": (1.0, 0.86, 0.78, 0.95),
    },
    "info": {
        "bg": (0.08, 0.11, 0.19, 0.96),          # deep slate-indigo
        "border": (0.36, 0.65, 1.0, 0.80),       # crisp luminous blue
        "accent": (0.36, 0.65, 1.0, 1.0),
        "badge_fg": (0.62, 0.82, 1.0, 1.0),
        "title_fg": (0.96, 0.98, 1.0, 1.0),
        "body_fg": (0.85, 0.90, 0.97, 0.95),
        "btn_bg": (1.0, 1.0, 1.0, 0.12),
        "btn_fg": (0.80, 0.90, 1.0, 0.95),
    },
}


def _color(rgba: tuple[float, float, float, float]) -> AppKit.NSColor:
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*rgba)


class _ToastCardView(AppKit.NSView):
    """Custom rounded Panopticon toast card with colored background and left accent stripe."""

    def initWithFrame_theme_snoozeRect_onDismiss_(
        self, frame, theme: dict, snooze_rect, on_dismiss: Callable[[], None]
    ):
        self = objc.super(_ToastCardView, self).initWithFrame_(frame)
        if self is None:
            return None
        self._theme = theme
        self._snooze_rect = snooze_rect
        self._on_dismiss = on_dismiss
        return self

    def isFlipped(self) -> bool:
        return True

    def acceptsFirstMouse_(self, _event) -> bool:
        return True

    def drawRect_(self, _dirty_rect) -> None:
        bounds = self.bounds()
        radius = 14.0
        inset = AppKit.NSInsetRect(bounds, 1.0, 1.0)
        bg_path = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(inset, radius, radius)

        AppKit.NSGraphicsContext.currentContext().saveGraphicsState()
        bg_path.addClip()

        _color(self._theme["bg"]).setFill()
        bg_path.fill()

        accent_rect = AppKit.NSMakeRect(inset.origin.x, inset.origin.y, 5.0, inset.size.height)
        _color(self._theme["accent"]).setFill()
        AppKit.NSBezierPath.fillRect_(accent_rect)

        if self._snooze_rect is not None:
            pill = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                self._snooze_rect, 6.0, 6.0
            )
            _color(self._theme["btn_bg"]).setFill()
            pill.fill()

        AppKit.NSGraphicsContext.currentContext().restoreGraphicsState()

        _color(self._theme["border"]).setStroke()
        bg_path.setLineWidth_(1.25)
        bg_path.stroke()

    def mouseDown_(self, _event) -> None:
        if self._on_dismiss:
            self._on_dismiss()


class _ToastActionTarget(Foundation.NSObject):
    """Receives button clicks and auto-dismiss timer callbacks on the main thread."""

    def initWithDismiss_onSnooze_(
        self, on_dismiss: Callable[[], None], on_snooze: Callable[[], None] | None
    ):
        self = objc.super(_ToastActionTarget, self).init()
        if self is None:
            return None
        self._on_dismiss = on_dismiss
        self._on_snooze = on_snooze
        return self

    def dismissClicked_(self, _sender) -> None:
        self._on_dismiss()

    def snoozeClicked_(self, _sender) -> None:
        if self._on_snooze:
            self._on_snooze()
        self._on_dismiss()

    def autoDismiss_(self, _timer) -> None:
        self._on_dismiss()


def _make_label(
    frame,
    text: str,
    font: AppKit.NSFont,
    color: AppKit.NSColor,
    wraps: bool = False,
) -> AppKit.NSTextField:
    field = AppKit.NSTextField.alloc().initWithFrame_(frame)
    field.setStringValue_(text)
    field.setBezeled_(False)
    field.setDrawsBackground_(False)
    field.setEditable_(False)
    field.setSelectable_(False)
    field.setFont_(font)
    field.setTextColor_(color)
    if wraps:
        field.setUsesSingleLineMode_(False)
        field.cell().setWraps_(True)
        field.cell().setLineBreakMode_(AppKit.NSLineBreakByWordWrapping)
    else:
        field.setUsesSingleLineMode_(True)
        field.cell().setLineBreakMode_(AppKit.NSLineBreakByTruncatingTail)
    return field


class ToastManager:
    """Manages a single custom floating Panopticon toast banner on the AppKit main thread."""

    def __init__(self, on_snooze: Callable[[], None] | None = None) -> None:
        self._on_snooze = on_snooze
        self._panel: AppKit.NSPanel | None = None
        self._timer: Foundation.NSTimer | None = None
        self._target: _ToastActionTarget | None = None

    def dismiss(self) -> None:
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None
        if self._panel is not None:
            panel = self._panel
            self._panel = None
            panel.orderOut_(None)
            panel.setContentView_(None)
        self._target = None

    def show(
        self,
        message: str,
        title: str = "Panopticon",
        subtitle: str = "Focus check",
        style: str = "alert",
        sound: str | None = "Glass",
        duration: float = 8.0,
    ) -> None:
        """Display the custom Panopticon floating toast banner (must be called on main thread)."""
        self.dismiss()

        display_msg = message if len(message) <= 180 else message[:179] + "…"
        theme = THEMES.get(style, THEMES["alert"])
        width = 392.0
        text_x = 76.0
        text_w = width - text_x - 20.0

        body_font = AppKit.NSFont.systemFontOfSize_(13.0)
        attrs = {AppKit.NSFontAttributeName: body_font}
        ns_msg = Foundation.NSString.stringWithString_(display_msg)
        measured = ns_msg.boundingRectWithSize_options_attributes_(
            Foundation.NSMakeSize(text_w, 120.0),
            AppKit.NSStringDrawingUsesLineFragmentOrigin | AppKit.NSStringDrawingUsesFontLeading,
            attrs,
        )
        body_h = max(22.0, min(88.0, float(measured.size.height) + 6.0))
        show_snooze = style == "alert" and self._on_snooze is not None
        footer_h = 28.0 if show_snooze else 10.0
        height = 42.0 + body_h + footer_h
        snooze_rect = (
            Foundation.NSMakeRect(text_x, 38.0 + body_h, 92.0, 20.0) if show_snooze else None
        )

        # Position in top-right of the screen containing the mouse (fallback: main screen)
        mouse_loc = AppKit.NSEvent.mouseLocation()
        target_screen = AppKit.NSScreen.mainScreen()
        for scr in AppKit.NSScreen.screens():
            if Foundation.NSPointInRect(mouse_loc, scr.frame()):
                target_screen = scr
                break
        vis = target_screen.visibleFrame()
        x = float(vis.origin.x + vis.size.width - width - 16.0)
        y = float(vis.origin.y + vis.size.height - height - 14.0)

        style_mask = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
        panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            Foundation.NSMakeRect(x, y, width, height),
            style_mask,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        panel.setOpaque_(False)
        panel.setBackgroundColor_(AppKit.NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setLevel_(AppKit.NSStatusWindowLevel)
        panel.setHidesOnDeactivate_(False)
        panel.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorTransient
        )

        target = _ToastActionTarget.alloc().initWithDismiss_onSnooze_(self.dismiss, self._on_snooze)
        self._target = target

        card = _ToastCardView.alloc().initWithFrame_theme_snoozeRect_onDismiss_(
            Foundation.NSMakeRect(0, 0, width, height),
            theme,
            snooze_rect,
            self.dismiss,
        )

        icon_path = ASSETS_DIR / "app_icon_128.png"
        if icon_path.exists():
            ns_img = AppKit.NSImage.alloc().initByReferencingFile_(str(icon_path))
            icon_size = 46.0
            icon_y = max(14.0, (height - icon_size) / 2.0 - (4.0 if show_snooze else 0.0))
            img_view = AppKit.NSImageView.alloc().initWithFrame_(
                Foundation.NSMakeRect(18.0, icon_y, icon_size, icon_size)
            )
            img_view.setImage_(ns_img)
            img_view.setImageScaling_(AppKit.NSImageScaleProportionallyUpOrDown)
            card.addSubview_(img_view)

        title_label = _make_label(
            Foundation.NSMakeRect(text_x, 12.0, 120.0, 18.0),
            title,
            AppKit.NSFont.boldSystemFontOfSize_(13.5),
            _color(theme["title_fg"]),
        )
        card.addSubview_(title_label)

        if subtitle:
            sub_label = _make_label(
                Foundation.NSMakeRect(text_x + 86.0, 13.5, text_w - 110.0, 16.0),
                subtitle.upper(),
                AppKit.NSFont.boldSystemFontOfSize_(10.5),
                _color(theme["badge_fg"]),
            )
            card.addSubview_(sub_label)

        close_btn = AppKit.NSButton.alloc().initWithFrame_(
            Foundation.NSMakeRect(width - 28.0, 9.0, 20.0, 20.0)
        )
        close_btn.setTitle_("×")
        close_btn.setBordered_(False)
        close_btn.setFont_(AppKit.NSFont.systemFontOfSize_(15.0))
        close_btn.setContentTintColor_(_color(theme["body_fg"]))
        close_btn.setTarget_(target)
        close_btn.setAction_("dismissClicked:")
        card.addSubview_(close_btn)

        body_label = _make_label(
            Foundation.NSMakeRect(text_x, 34.0, text_w, body_h),
            display_msg,
            body_font,
            _color(theme["body_fg"]),
            wraps=True,
        )
        card.addSubview_(body_label)

        if show_snooze and snooze_rect is not None:
            snooze_btn = AppKit.NSButton.alloc().initWithFrame_(snooze_rect)
            snooze_btn.setTitle_(f"Snooze {SNOOZE_MINUTES}m")
            snooze_btn.setBordered_(False)
            snooze_btn.setFont_(AppKit.NSFont.systemFontOfSize_(11.0))
            snooze_btn.setContentTintColor_(_color(theme["btn_fg"]))
            snooze_btn.setTarget_(target)
            snooze_btn.setAction_("snoozeClicked:")
            card.addSubview_(snooze_btn)

        panel.setContentView_(card)
        panel.setAlphaValue_(0.0)
        panel.orderFrontRegardless()

        AppKit.NSAnimationContext.beginGrouping()
        AppKit.NSAnimationContext.currentContext().setDuration_(0.22)
        panel.animator().setAlphaValue_(1.0)
        AppKit.NSAnimationContext.endGrouping()

        if sound:
            ns_sound = AppKit.NSSound.soundNamed_(sound)
            if ns_sound is not None:
                ns_sound.play()

        self._panel = panel
        timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            duration,
            target,
            "autoDismiss:",
            None,
            False,
        )
        Foundation.NSRunLoop.mainRunLoop().addTimer_forMode_(
            timer, Foundation.NSRunLoopCommonModes
        )
        self._timer = timer
