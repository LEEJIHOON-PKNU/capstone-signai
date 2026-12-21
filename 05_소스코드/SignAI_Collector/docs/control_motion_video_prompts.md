# Control Motion Reference Video Prompts

Use these prompts to create reference videos for labels that do not exist in the KSL source video set. Keep the final video files in `SignAI_Collector/docs/media/` and then add one row per label to `SignAI_Collector/data/media_manifest.csv`.

Recommended output:
- Duration: 5 seconds
- Framing: standing person, full upper body and both hands visible
- Camera: fixed front camera, eye-level, no zoom
- Background: plain light background
- Style: realistic reference video, no subtitles, no logos, no watermark
- Loop: first and last frames should return to the same neutral standing posture

CSV rows to add after creating files:

```csv
end,end_reference.mp4,video
idle,idle_reference.mp4,video
transition,transition_reference.mp4,video
```

## end

Prompt:

```text
Create a realistic 5-second reference video of one adult standing in front of a plain light background, full upper body and both hands visible. The person starts in a neutral signing-ready pose with both hands raised around the lower chest. Over one smooth motion, the person clearly lowers both hands to a natural rest position at the sides of the body, signaling that signing is finished. Hold the final rest pose for one second. Fixed front camera, no text, no logo, no watermark, no extra objects.
```

Negative prompt:

```text
Do not add captions, hand labels, arrows, camera movement, extra people, exaggerated facial expression, or any meaningful Korean Sign Language word motion other than the simple end signal.
```

## idle

Prompt:

```text
Create a realistic 5-second reference video of one adult standing still in front of a plain light background, full upper body and both hands visible. The person keeps both arms relaxed naturally at the sides and does not perform any sign. Only natural breathing and very small posture micro-movements are allowed. Fixed front camera, no text, no logo, no watermark, no extra objects.
```

Negative prompt:

```text
Do not move the hands into a signing pose, do not point, do not wave, do not add subtitles, and do not create any recognizable sign motion.
```

## transition

Prompt:

```text
Create a realistic 5-second reference video of one adult standing in front of a plain light background, full upper body and both hands visible. The person starts with both hands in a neutral signing-ready pose near the lower chest, then makes a small relaxed repositioning movement between signs, moving both hands slightly outward and back to the neutral signing-ready pose without forming any recognizable word or letter. The motion should look like a natural pause between signs, not a specific sign. Fixed front camera, no text, no logo, no watermark, no extra objects.
```

Negative prompt:

```text
Do not create a specific Korean Sign Language word, number, letter, pointing gesture, greeting, or waving motion. Do not add captions, arrows, camera movement, extra people, or props.
```
