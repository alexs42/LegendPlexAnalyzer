# Recorded narration

Run these commands from the video directory. The ten local MP3s correspond to [chapters.json](chapters.json). The direction at the beginning of each recording and the pause markers are silent instructions. [Narration](../narration.json) contains the display text used for the subtitles.

```bash
bash build.sh check-voice
bash build.sh final
venv/bin/python share4.py
venv/bin/python check4.py sound
venv/bin/python check4.py media
source ./env3.sh
"$LPA" review4.py
```

The final build uses the saved pictures from the third cut and a CPU recogniser. It does not contact the Assistant or send audio to a service. The first command is optional. It performs the full alignment and assembly in `work/v3/check` without encoding picture. The final command creates a [captioned frame gallery](../work/v3/final/frames.html) for review. The third cut and the [placeholder proof](../work/v3/placeholder/) are separate.

## Alignment

[The local aligner](../align4.py) uses the Wav2Vec2 English CTC model, with the model file and vocabulary under `work/v3/local/wav2vec`. The installed environment in `venv` contains NumPy and ONNX Runtime. Model revision `a19f851b3d42865797e410752b4c570c871e4825` of `Xenova/wav2vec2-base-960h` supplies `onnx/model.onnx` and `vocab.json`. Cached frame predictions in `work/v3/local/ctc` are keyed by audio and model hashes. The decoded transcript is compared with the spoken script, then the character path assigns times to the words. A timing or coverage failure stops the build. Run `venv/bin/python test_alignment4.py` after the final build to test negative cases.

[The timeline](../work/v3/final/voice_timeline.json) lists each segment by ID. The source start and end are word anchors calibrated to the voice tool’s timing convention. The raw CTC emissions remain available on each word. Master times `on` and `off` correspond to the two anchors. The edit keeps the entire decoded chapter with short fades in quiet handles and adds room where needed. Caption edges follow the measured speech within each segment, including low-level initial consonants. Interior caption breaks and the picture edit use the mapped display words.

The historical `bash build.sh sample` command exercises the old fixed-pause test file only. Production builds use [word alignment](../voice4.py) for the recorded voice.
