"""One in-memory camera snapshot per Orwell check. Never open an audio input."""

from __future__ import annotations

import base64
import threading
import time
from typing import Callable

import AVFoundation as AV
import CoreMedia
import dispatch
import Foundation
import objc
import Quartz
from PyObjCTools import AppHelper

_FRAME_TIMEOUT_SECONDS = 4.0
_EXPOSURE_SETTLE_SECONDS = 0.25
PERMISSION_HINT = "Allow Panopticon in System Settings → Privacy & Security → Camera."


def request_access(callback: Callable[[bool], None]) -> None:
    # Only an explicit menu click may trigger the macOS permission prompt.
    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo)
    if status == AV.AVAuthorizationStatusNotDetermined:
        AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
            AV.AVMediaTypeVideo, lambda granted: AppHelper.callAfter(callback, granted)
        )
    else:
        callback(status == AV.AVAuthorizationStatusAuthorized)


class _CameraFrame(
    Foundation.NSObject, protocols=[objc.protocolNamed("AVCaptureVideoDataOutputSampleBufferDelegate")]
):
    def init(self):
        self = objc.super(_CameraFrame, self).init()
        if self is not None:
            self.ready = threading.Event()
            self.jpeg = None
            self.error = None
            self.first_frame = None
        return self

    def captureOutput_didOutputSampleBuffer_fromConnection_(self, output, sample, connection):
        # Skip dark startup frames while the camera adjusts its exposure.
        if self.ready.is_set():
            return
        now = time.monotonic()
        if self.first_frame is None:
            self.first_frame = now
        if now - self.first_frame < _EXPOSURE_SETTLE_SECONDS:
            return
        try:
            buffer = CoreMedia.CMSampleBufferGetImageBuffer(sample)
            image = Quartz.CIImage.imageWithCVPixelBuffer_(buffer)
            context = Quartz.CIContext.contextWithOptions_(None)
            color = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
            data = context.JPEGRepresentationOfImage_colorSpace_options_(image, color, {})
            if data:
                self.jpeg = base64.b64encode(bytes(data)).decode("ascii")
        except Exception as exc:
            # Report failures on the watcher thread, outside the native callback.
            self.error = str(exc)
        finally:
            self.ready.set()


def capture_camera() -> str:
    """Run on the watcher thread and release the camera before model inference."""
    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo)
    if status != AV.AVAuthorizationStatusAuthorized:
        raise PermissionError(PERMISSION_HINT)
    device = AV.AVCaptureDevice.defaultDeviceWithMediaType_(AV.AVMediaTypeVideo)
    if device is None:
        raise RuntimeError("No camera connected")
    source, error = AV.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
    if source is None:
        raise RuntimeError(error.localizedDescription())

    session = AV.AVCaptureSession.alloc().init()
    output = AV.AVCaptureVideoDataOutput.alloc().init()
    session.addInput_(source)
    session.addOutput_(output)
    if session.canSetSessionPreset_(AV.AVCaptureSessionPreset640x480):
        session.setSessionPreset_(AV.AVCaptureSessionPreset640x480)

    frame = _CameraFrame.alloc().init()
    queue = dispatch.dispatch_queue_create(b"local.panopticon.camera", None)
    output.setSampleBufferDelegate_queue_(frame, queue)
    try:
        session.startRunning()
        if not session.isRunning() or not frame.ready.wait(_FRAME_TIMEOUT_SECONDS) or not frame.jpeg:
            raise RuntimeError(frame.error or "No image from camera")
        return frame.jpeg
    finally:
        output.setSampleBufferDelegate_queue_(None, None)
        session.stopRunning()
