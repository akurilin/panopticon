"""One reusable, local WebKit window for the focus timeline."""

import json
import logging
import sqlite3
from pathlib import Path

import AppKit
import Foundation
import objc

from panopticon.history import History

PAGE = Path(__file__).with_name("analytics.html")
WEBKIT = "/System/Library/Frameworks/WebKit.framework"
WINDOW_STYLE = (
    AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
    | AppKit.NSWindowStyleMaskResizable | AppKit.NSWindowStyleMaskMiniaturizable
)
PREFERRED_WIDTH = 1440
PREFERRED_HEIGHT = 1040
SCREEN_MARGIN = 16
logger = logging.getLogger("panopticon")


def _initial_content_rect(visible_frame):
    # Fit the title bar as well as the chart between the menu bar and Dock.
    available = AppKit.NSWindow.contentRectForFrameRect_styleMask_(visible_frame, WINDOW_STYLE)
    width = min(PREFERRED_WIDTH, available.size.width - 2 * SCREEN_MARGIN)
    height = min(PREFERRED_HEIGHT, available.size.height - 2 * SCREEN_MARGIN)
    return AppKit.NSMakeRect(
        available.origin.x + (available.size.width - width) // 2,
        available.origin.y + (available.size.height - height) // 2,
        width, height,
    )


class _AnalyticsWindow(AppKit.NSWindow):
    def performKeyEquivalent_(self, event):
        # The menu bar app has no File menu to handle Command-W for WebKit.
        modifiers = event.modifierFlags() & AppKit.NSEventModifierFlagDeviceIndependentFlagsMask
        modifiers &= ~AppKit.NSEventModifierFlagCapsLock
        if modifiers == AppKit.NSEventModifierFlagCommand and event.charactersIgnoringModifiers().lower() == "w":
            self.performClose_(self)
            return True
        return objc.super(_AnalyticsWindow, self).performKeyEquivalent_(event)


class AnalyticsWindow(Foundation.NSObject):
    def initWithHistory_(self, history: History):
        self = objc.super(AnalyticsWindow, self).init()
        if self is None:
            return None
        self.history = history

        # Load system WebKit on first use. No local server or exported copy of the data.
        Foundation.NSBundle.bundleWithPath_(WEBKIT).load()
        config = objc.lookUpClass("WKWebViewConfiguration").new()
        config.userContentController().addScriptMessageHandler_name_(self, "history")
        content = _initial_content_rect(AppKit.NSScreen.mainScreen().visibleFrame())
        frame = AppKit.NSMakeRect(0, 0, content.size.width, content.size.height)
        self.view = objc.lookUpClass("WKWebView").alloc().initWithFrame_configuration_(frame, config)
        self.window = _AnalyticsWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            content, WINDOW_STYLE, AppKit.NSBackingStoreBuffered, False,
        )
        self.window.setReleasedWhenClosed_(False)
        self.window.setTitle_("Panopticon — Analytics")
        self.window.setContentMinSize_(AppKit.NSMakeSize(640, 500))
        self.window.setContentView_(self.view)
        self.view.loadHTMLString_baseURL_(PAGE.read_text(encoding="utf-8"), None)
        return self

    def show(self):
        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        if not self.view.isLoading():
            self.view.evaluateJavaScript_completionHandler_("refresh()", None)

    def userContentController_didReceiveScriptMessage_(self, _controller, message):
        # The page requests only its visible range, including on a live refresh.
        if not self.window.isVisible():
            return
        start, end, include_labels = message.body()
        try:
            data = self.history.read(start, end, include_labels=include_labels)
        except sqlite3.Error:
            logger.exception("event=history_read_failed")
            data = None
        payload = json.dumps(data, separators=(",", ":"))
        self.view.evaluateJavaScript_completionHandler_(f"render({payload})", None)
