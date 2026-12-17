# vision/

Screen agent, desk camera object memory, calorie scan. Built in **Step 13**.

## Now: text in images (Step 6.5 fixes part 4)

`RobinOCR.swift` → `vision/build/robin-ocr`: Apple Vision (`VNRecognizeTextRequest`), on-device, two passes (English,
then Hindi; Vision reads one script per pass), read-only, JSON lines out. Robin runs it during sync on WhatsApp photos
and email image attachments (`core/media.py`); the text goes through the same awareness rules + judging as messages.

```bash
mkdir -p vision/build
swiftc -O -swift-version 5 vision/RobinOCR.swift -o vision/build/robin-ocr
vision/build/robin-ocr --languages        # en-US and hi-IN must be listed
```

Measured on macOS 27.3 with a made-up notice image (English + Hindi lines): both lines read, 0.6 s warm (the very
first run loads Vision's models: ~12-24 s once).
