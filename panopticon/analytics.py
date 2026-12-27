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
logger = logging.getLogger("panopticon")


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
        frame = AppKit.NSMakeRect(0, 0, 1000, 740)
        self.view = objc.lookUpClass("WKWebView").alloc().initWithFrame_configuration_(frame, config)
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame,
            AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
            | AppKit.NSWindowStyleMaskResizable | AppKit.NSWindowStyleMaskMiniaturizable,
            AppKit.NSBackingStoreBuffered, False,
        )
        self.window.setReleasedWhenClosed_(False)
        self.window.setTitle_("Panopticon — Analytics")
        self.window.setContentMinSize_(AppKit.NSMakeSize(640, 500))
        self.window.setContentView_(self.view)
        self.window.center()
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
