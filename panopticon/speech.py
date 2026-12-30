"""Rolling microphone audio and on-device Apple Speech recognition for Orwell Mode."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import cache
from typing import Callable

import AVFoundation as AV
import CoreMedia as CM
import dispatch
import Foundation
import objc
import Speech
from PyObjCTools import AppHelper

WINDOW_SECONDS = 30
_SAMPLE_RATE = 16_000
_CHANNELS = 1
_SAMPLE_BITS = 16
_FRAME_BYTES = _CHANNELS * _SAMPLE_BITS // 8
_WINDOW_BYTES = WINDOW_SECONDS * _SAMPLE_RATE * _FRAME_BYTES
_RECOGNITION_TIMEOUT = 10
# SFSpeechRecognitionTask reports silence as an error.
_NO_SPEECH = ("kAFAssistantErrorDomain", 1110)
_MIC_HINT = "Allow Panopticon in System Settings → Privacy & Security → Microphone."
_SPEECH_HINT = "Allow Panopticon in System Settings → Privacy & Security → Speech Recognition."
_LOCAL_ONLY = "On-device speech recognition is unavailable for your current language."
logger = logging.getLogger("panopticon")


@dataclass(frozen=True)
class Transcript:
    text: str
    spoken_seconds: float


@cache
def _discovery():
    return AV.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
        [AV.AVCaptureDeviceTypeBuiltInMicrophone], AV.AVMediaTypeAudio,
        AV.AVCaptureDevicePositionUnspecified,
    )


def microphones() -> dict[str, AV.AVCaptureDevice]:
    return {str(d.uniqueID()): d for d in _discovery().devices() if d.isConnected()}


def _recognizer():
    recognizer = Speech.SFSpeechRecognizer.new()
    if not recognizer or not recognizer.supportsOnDeviceRecognition():
        raise RuntimeError(_LOCAL_ONLY)
    return recognizer


def request_access(callback: Callable[[str], None]) -> None:
    """Prompt only on an explicit click. Return an empty message on success."""
    def speech_result(status):
        if status != Speech.SFSpeechRecognizerAuthorizationStatusAuthorized:
            callback(_SPEECH_HINT)
            return
        try:
            _recognizer()
        except RuntimeError:
            callback(_LOCAL_ONLY)
            return
        callback("")

    def mic_result(granted):
        if not granted:
            callback(_MIC_HINT)
            return
        Speech.SFSpeechRecognizer.requestAuthorization_(
            lambda status: AppHelper.callAfter(speech_result, status)
        )

    AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
        AV.AVMediaTypeAudio, lambda granted: AppHelper.callAfter(mic_result, granted)
    )


class _AudioBuffer(
    Foundation.NSObject, protocols=[objc.protocolNamed("AVCaptureAudioDataOutputSampleBufferDelegate")]
):
    def init(self):
        self = objc.super(_AudioBuffer, self).init()
        if self is not None:
            self.lock = threading.Lock()
            self.chunks = deque()
            self.size = 0
        return self

    def captureOutput_didOutputSampleBuffer_fromConnection_(self, output, sample, connection):
        # Copy the PCM bytes before returning the sample to AVFoundation's pool.
        block = CM.CMSampleBufferGetDataBuffer(sample)
        if block is None:
            return
        size = CM.CMBlockBufferGetDataLength(block)
        status, audio = CM.CMBlockBufferCopyDataBytes(block, 0, size, None)
        if status == CM.kCMBlockBufferNoErr and size:
            self.append(audio, time.monotonic())

    @objc.python_method
    def append(self, audio: bytes, now: float) -> None:
        with self.lock:
            self.chunks.append((now, audio))
            self.size += len(audio)
            self.trim(now)

    @objc.python_method
    def trim(self, now: float) -> None:
        while self.chunks and self.chunks[0][0] <= now - WINDOW_SECONDS:
            self.size -= len(self.chunks.popleft()[1])
        # Driver callbacks can arrive in batches. Bound the actual PCM duration too.
        while self.size > _WINDOW_BYTES:
            at, chunk = self.chunks.popleft()
            excess = self.size - _WINDOW_BYTES
            if excess < len(chunk):
                self.chunks.appendleft((at, chunk[excess:]))
            self.size -= min(excess, len(chunk))

    @objc.python_method
    def snapshot(self) -> bytes:
        # Trim by time as well as sample count in case the device stalled.
        with self.lock:
            self.trim(time.monotonic())
            return b"".join(audio for _, audio in self.chunks)


def _pcm_buffer(audio: bytes):
    fmt = AV.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
        AV.AVAudioPCMFormatInt16, _SAMPLE_RATE, _CHANNELS, False
    )
    frames = len(audio) // _FRAME_BYTES
    buffer = AV.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(fmt, frames)
    buffer.setFrameLength_(frames)
    buffer.mutableAudioBufferList()[0].mData[:] = audio
    return buffer


class Microphone:
    """Capture continuously between checks. Only transcribe a snapshot on demand."""

    def __init__(self, device_id: str | None):
        status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
        if status != AV.AVAuthorizationStatusAuthorized:
            raise PermissionError(_MIC_HINT)
        if Speech.SFSpeechRecognizer.authorizationStatus() != Speech.SFSpeechRecognizerAuthorizationStatusAuthorized:
            raise PermissionError(_SPEECH_HINT)
        self.recognizer = _recognizer()
        device = (
            microphones().get(device_id) if device_id
            else AV.AVCaptureDevice.defaultDeviceWithMediaType_(AV.AVMediaTypeAudio)
        )
        if not device:
            raise RuntimeError("Microphone disconnected.")
        source, _ = AV.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
        if not source:
            raise RuntimeError("Cannot open the microphone.")

        self.session = AV.AVCaptureSession.new()
        self.output = AV.AVCaptureAudioDataOutput.alloc().init()
        self.output.setAudioSettings_({
            AV.AVFormatIDKey: AV.kAudioFormatLinearPCM,
            AV.AVSampleRateKey: _SAMPLE_RATE,
            AV.AVNumberOfChannelsKey: _CHANNELS,
            AV.AVLinearPCMBitDepthKey: _SAMPLE_BITS,
            AV.AVLinearPCMIsFloatKey: False,
            AV.AVLinearPCMIsBigEndianKey: False,
            AV.AVLinearPCMIsNonInterleaved: False,
        })
        self.session.addInput_(source)
        self.session.addOutput_(self.output)
        self.audio = _AudioBuffer.new()
        self.queue = dispatch.dispatch_queue_create(b"local.panopticon.microphone", None)
        self.output.setSampleBufferDelegate_queue_(self.audio, self.queue)
        self.device = device
        self.device_name = str(device.localizedName())
        self.done = threading.Event()
        self.task = None

    def start(self) -> None:
        self.session.startRunning()
        if not self.running:
            raise RuntimeError("Microphone unavailable.")
        logger.info("event=microphone_started device=%r", self.device_name)

    @property
    def running(self) -> bool:
        return self.device.isConnected() and self.session.isRunning()

    def stop(self) -> None:
        self.output.setSampleBufferDelegate_queue_(None, None)
        self.session.stopRunning()
        with self.audio.lock:
            self.audio.chunks.clear()
            self.audio.size = 0
        if self.task:
            self.task.cancel()
        self.done.set()
        logger.info("event=microphone_stopped")

    def transcribe(self) -> Transcript | None:
        audio = self.audio.snapshot()
        if not audio:
            return None
        if not self.recognizer.supportsOnDeviceRecognition() or not self.recognizer.isAvailable():
            raise RuntimeError(_LOCAL_ONLY)

        # The Speech callback runs independently of the watcher thread. Keep
        # results local to this request and never log recognized words.
        result = None
        failure = None
        done = self.done = threading.Event()

        def receive(recognition, error):
            nonlocal result, failure
            if error:
                failure = (str(error.domain()), error.code())
            elif recognition and recognition.isFinal():
                best = recognition.bestTranscription()
                text = str(best.formattedString()).strip()
                if text:
                    result = Transcript(text, sum(s.duration() for s in best.segments()))
            else:
                return
            done.set()

        request = Speech.SFSpeechAudioBufferRecognitionRequest.new()
        request.setRequiresOnDeviceRecognition_(True)
        request.setShouldReportPartialResults_(False)
        self.task = self.recognizer.recognitionTaskWithRequest_resultHandler_(request, receive)
        try:
            request.appendAudioPCMBuffer_(_pcm_buffer(audio))
            request.endAudio()
            if not done.wait(_RECOGNITION_TIMEOUT):
                self.task.cancel()
                raise TimeoutError("On-device transcription timed out.")
            if failure and failure != _NO_SPEECH:
                logger.warning("event=speech_error domain=%s code=%d", *failure)
                raise RuntimeError("On-device transcription unavailable.")
            return result
        finally:
            self.task = None
