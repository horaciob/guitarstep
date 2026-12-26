# Vendored third-party files

These files are copied verbatim (but one, below) so the web UI works offline, with no Node/npm and no build step.

| Path | Package | Version | License | Source |
|---|---|---|---|---|
| `i18next/i18next.js` | i18next (ESM build, `dist/esm/i18next.js`) | 27.2.17 | MIT (see `i18next/LICENSE`) | https://www.npmjs.com/package/i18next |
| `tasks-vision/vision_bundle.mjs` | @mediapipe/tasks-vision | 1.5.0 | Apache-2.0 | https://www.npmjs.com/package/@mediapipe/tasks-vision |
| `mediapipe/wasm/*` | @mediapipe/tasks-vision (`wasm/`) | 1.5.0 | Apache-2.0 | same package |
| `mediapipe/hand_landmarker.task` | MediaPipe Hand Landmarker model (float16) | 1 | Apache-2.0 | https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker |
| `spessasynth/spessasynth.js` | spessasynth_lib, `WorkletSynthesizer` and `Sequencer` only (with spessasynth_core, stb-vorbis and fflate inside) | 4.4.13 (core 4.4.16, stb-vorbis 0.0.8, fflate 0.8.3) | Apache-2.0 (see `spessasynth/LICENSE`); fflate MIT | https://www.npmjs.com/package/spessasynth_lib |
| `spessasynth/spessasynth_processor.min.js` | spessasynth_lib (`dist/`, without its source-map line) | 4.4.13 | Apache-2.0 | same package |
| `soundfont/GeneralUserGS.sf3` | GeneralUser GS by S. Christian Collins, compressed (SF3) by the SpessaSynth project | 2.0 | its own, free to use and include in software (see `soundfont/LICENSE.txt`; the author can't vouch for the origin of every sample) | https://github.com/spessasus/SpessaSynth/tree/master/soundfonts |

`spessasynth.js` is the one file that isn't a verbatim copy: npm's package imports others by name, which a browser
can't do, so it was joined into one file, once, outside the repo:
`echo 'export { WorkletSynthesizer, Sequencer } from "spessasynth_lib";' > in.js && npx esbuild in.js --bundle --minify --format=esm --outfile=spessasynth.js`

To update one, download the new package (`npm pack <name>@<version>`), copy the same files, and update this table.
