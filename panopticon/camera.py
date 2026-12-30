"""One in-memory camera snapshot per Orwell check. Never open an audio input."""

from __future__ import annotations

import base64
import logging
import threading
import time
from functools import cache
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
logger = logging.getLogger("panopticon")


@cache
def _discovery():
    # AVFoundation keeps the device list current as cameras come and go.
    external = getattr(AV, "AVCaptureDeviceTypeExternal", AV.AVCaptureDeviceTypeExternalUnknown)
    return AV.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
        [AV.AVCaptureDeviceTypeBuiltInWideAngleCamera, external],
        AV.AVMediaTypeVideo,
        AV.AVCaptureDevicePositionUnspecified,
    )


def camera_devices() -> dict[str, AV.AVCaptureDevice]:
    # Automatic uses the first device. Prefer the Mac's camera over virtual inputs like OBS.
    devices = sorted(
        _discovery().devices(),
        key=lambda device: device.deviceType() != AV.AVCaptureDeviceTypeBuiltInWideAngleCamera,
    )
    return {str(device.uniqueID()): device for device in devices if device.isConnected()}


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


def capture_camera(camera_id: str | None) -> str:
    """Run on the watcher thread and release the camera before model inference."""
    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeVideo)
    if status != AV.AVAuthorizationStatusAuthorized:
        raise PermissionError(PERMISSION_HINT)
    devices = camera_devices()
    # Only Automatic can fall back to a different device.
    device = next(iter(devices.values()), None) if camera_id is None else devices.get(camera_id)
    if device is None:
        raise RuntimeError("Selected camera disconnected" if camera_id else "No camera connected")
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
        logger.info("event=camera_captured device=%r", str(device.localizedName()))
        return frame.jpeg
    finally:
        output.setSampleBufferDelegate_queue_(None, None)
        session.stopRunning()
