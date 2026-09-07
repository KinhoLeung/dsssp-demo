# EQ component JSON format v1

The editable source of truth is `eq-component.jsonc`, which contains Chinese
`//` comments. The normative machine-readable shape is
`eq-component.schema.json`.

Compression and firmware packaging are intentionally outside this format draft.
No generated EQ JSON, gzip artifact or compression script is retained at this
stage. When the build pipeline is implemented later, it must parse JSONC safely,
remove comments and emit strict JSON before compression.

This project accepts comments but not trailing commas. Keeping all other syntax
identical to standard JSON ensures that the future build output is unambiguous.

## Structure

An EQ component has four independent parts:

- identity: `id`, `type`, `componentVersion`, `displayName`;
- state source: `stateResourceId` identifies the State Service EQ resource;
- graph coordinates: `scale` maps directly to `GraphScale`;
- appearance: `theme` is a partial override of the versioned `stylePreset`.

EQ filter data is never stored in this JSON. Point count, `point_id`, bypass,
filter type, frequency, gain, Q and every current value are returned by
`State.GetSnapshot` and updated by `State.StateChanged`. The Controller uses
`stateResourceId` only to select that State resource and builds each
`GraphFilter` from the returned EQ state.

## Omission and inheritance

`stylePreset` is required so omitted visual fields have deterministic defaults.
For v1 its value is `dcp.eq.dark.v1`. A missing `theme` field or missing nested
theme property inherits the corresponding preset value. `null` is not accepted;
omit a property to inherit it.

The device may control appearance inside the EQ component. The Controller still
owns the component's outer size, responsive placement, navigation and other
platform-level layout.

## Color representation

Colors use `#RRGGBB` or `#RRGGBBAA`. The optional alpha byte is last, following
CSS notation. Opacity fields multiply the color alpha and are constrained to
the range 0 through 1.

## Scale semantics

- `minFreq` and `maxFreq` limit point editing; `displayMinFreq` and
  `displayMaxFreq` only change graph scaling.
- `minGain` and `maxGain` limit point editing; `displayMinGain` and
  `displayMaxGain` only change graph scaling.
- A non-empty `frequencyTicks` replaces automatic ticks generated from
  `octaveTicks`.
- `majorTicks` chooses which frequency grid lines use the major width.
- `octaveLabels` chooses which frequencies receive text labels.
- `dbSteps=0` disables the dB grid. When `dbLabels=false`, neither dB values nor
  the dB unit is drawn.

## Semantic validation beyond JSON Schema

The Flutter parser and the build-time schema compiler must additionally enforce:

1. `0 < minFreq < maxFreq <= sampleRate / 2`;
2. `0 < displayMinFreq <= minFreq < maxFreq <= displayMaxFreq <= sampleRate / 2`;
3. `displayMinGain <= minGain < maxGain <= displayMaxGain`;
4. `0 < minQ <= maxQ`;
5. frequency arrays are strictly increasing and inside the display range;
6. every `majorTicks` value is present in the effective frequency grid;
7. `dbLabelSteps`, when present with a nonzero `dbSteps`, is an integer multiple
   of `dbSteps`;
8. the resource identified by `stateResourceId` exists and returns EQ state;
9. every key in `theme.filters.pointStyles` is a decimal `point_id` returned by
   that State resource; unknown IDs are ignored and unstyled points inherit the
   default point style;
10. State values outside the component editing limits are rejected as a device
    or schema mismatch rather than silently clamped.

## Flutter mapping

The adapter maps the JSON to the existing package as follows:

| JSON                          | Flutter                                                     |
| ----------------------------- | ----------------------------------------------------------- |
| `scale`                       | `GraphScale`                                                |
| `theme.background.gradient`   | `GraphBackgroundGradientTheme`                              |
| `theme.background.grid`       | `GraphGridTheme` and `GraphLineWidths`                      |
| `theme.background.axisLabel`  | `GraphBackgroundTheme.labelStyle`                           |
| `theme.background.tracker`    | `GraphTrackerTheme`                                         |
| `theme.responseCurve`         | `GraphCurveTheme`                                           |
| `theme.spectrum`              | `GraphSpectrumTheme`                                        |
| `theme.filters.curve`         | `FilterCurveStateTheme`                                     |
| `theme.filters.point`         | `FilterPointTheme` plus per-state widget overrides          |
| `theme.filters.zeroGainPoint` | `ZeroPointTheme` plus fill-opacity override                 |
| `theme.filters.pointStyles`   | point-indexed `GraphThemeFilterColors` and widget overrides |
| `theme.filters.curveFill`     | `GraphFiltersTheme.fill` and `gradientOpacity`              |

`pointStyles` uses stable numeric `point_id` values returned by State Service,
not array indexes. The adapter resolves those IDs to the order of the current
State snapshot before constructing Flutter theme objects.
