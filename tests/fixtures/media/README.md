# Synthetic media fixtures

`synthetic-two-track-5s.mkv` is the sample the three-system playback check plays
(`tools/validation/playback_check.py`, `tests/test_playback_three_systems.py`). It is synthetic: FFmpeg's own test
picture and two generated sounds. It holds no recording, voice, game footage or personal content, and no real
recording is ever added to this folder.

- Matroska, 5.02 seconds, 133,305 bytes.
- Video: H.264, 320x180, 30 frames a second (FFmpeg `testsrc2`).
- Audio track 1, titled `Mic`: a 440 Hz tone, AAC, 48 kHz mono.
- Audio track 2, titled `Game`: quiet pink noise, AAC, 48 kHz mono.
- Two titled audio tracks, like an OBS recording with the microphone and the game on separate tracks.
- SHA-256 `701974d700a0b485300bafff4c77885d22d4b9c452fd88095c2d100365e9bfed` (the check and the test refuse any
  other file).

Made on Ubuntu 24.04 with FFmpeg 6.1.1 (libx264, native AAC encoder), with all container metadata dropped:

```
ffmpeg -hide_banner -v error -y -f lavfi -i "testsrc2=s=320x180:r=30:d=5" -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=5" -f lavfi -i "anoisesrc=color=pink:amplitude=0.05:sample_rate=48000:duration=5" -map 0:v -map 1:a -map 2:a -c:v libx264 -preset veryslow -crf 32 -pix_fmt yuv420p -g 30 -c:a aac -b:a 48k -ac 1 -metadata:s:a:0 title=Mic -metadata:s:a:1 title=Game -map_metadata -1 -fflags +bitexact -flags:v +bitexact -flags:a +bitexact synthetic-two-track-5s.mkv
```

Another FFmpeg version may encode different bytes. If the sample is ever remade, update the SHA-256 in
`tools/validation/playback_check.py`, `tests/test_playback_three_systems.py` and this file together.
