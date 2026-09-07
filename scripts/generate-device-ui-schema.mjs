import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const rootDir = process.cwd();
const sourcePath = path.join(rootDir, "deviceDB.json");
const outputPath = path.join(rootDir, "device-ui-schema.production-example.json");
const sourceJson = fs.readFileSync(sourcePath, "utf8");
const source = JSON.parse(sourceJson);

const text = (zhCN, en) => ({ "zh-CN": zhCN, en });

const categories = [
  { id: 1, key: "system", displayName: text("系统", "System") },
  { id: 2, key: "music", displayName: text("音乐", "Music") },
  { id: 3, key: "mic", displayName: text("麦克风", "Microphone") },
  { id: 4, key: "reverb", displayName: text("混响", "Reverb") },
  { id: 5, key: "echo", displayName: text("回声", "Echo") },
  { id: 6, key: "main_output", displayName: text("主输出", "Main Output") },
  { id: 7, key: "sub_output", displayName: text("超低音输出", "Sub Output") },
  { id: 8, key: "center", displayName: text("中置输出", "Center") },
  { id: 9, key: "surround", displayName: text("环绕输出", "Surround") }
];

const parameterNames = {
  bleName: text("蓝牙名称", "Bluetooth Name"),
  panelLock: text("面板锁定", "Panel Lock"),
  mute: text("静音", "Mute"),
  musicMaxVolume: text("音乐最大音量", "Music Maximum Volume"),
  micMaxVolume: text("麦克风最大音量", "Microphone Maximum Volume"),
  effectMaxVolume: text("效果最大音量", "Effect Maximum Volume"),
  musicDefaultVolume: text("音乐默认音量", "Music Default Volume"),
  micDefaultVolume: text("麦克风默认音量", "Microphone Default Volume"),
  effectDefaultVolume: text("效果默认音量", "Effect Default Volume"),
  useDefaultVolume: text("使用默认音量", "Use Default Volume"),
  currentModeIndex: text("当前模式", "Current Mode"),
  musicVolume: text("音乐音量", "Music Volume"),
  micVolume: text("麦克风音量", "Microphone Volume"),
  effectVolume: text("效果音量", "Effect Volume"),
  controlMode: text("输出控制模式", "Output Control Mode"),
  sceneMode: text("输出场景", "Output Scene"),
  micDetectionThreshold: text("麦克风检测阈值", "Microphone Detection Threshold"),
  micDetectionTime: text("麦克风检测时间", "Microphone Detection Time"),
  bypass: text("旁路", "Bypass"),
  inputGain: text("输入增益", "Input Gain"),
  btGain: text("蓝牙增益", "Bluetooth Gain"),
  udiskGain: text("U盘增益", "USB Disk Gain"),
  musicPitch: text("音乐变调", "Music Pitch"),
  inputSelect: text("输入源", "Input Source"),
  bass: text("低音", "Bass"),
  mid: text("中音", "Mid"),
  midFreq: text("中音频率", "Mid Frequency"),
  treble: text("高音", "Treble"),
  gate: text("噪声门阈值", "Gate Threshold"),
  frameTime: text("检测帧时间", "Frame Time"),
  atkTime: text("启动时间", "Attack Time"),
  relTime: text("释放时间", "Release Time"),
  micEqJointDebugging: text("麦克风均衡器联调", "Microphone EQ Link"),
  micAVolume: text("麦克风 A 音量", "Microphone A Volume"),
  micBVolume: text("麦克风 B 音量", "Microphone B Volume"),
  micFBX: text("防啸叫等级", "Feedback Suppression"),
  threshold: text("阈值", "Threshold"),
  ratio: text("压缩比", "Ratio"),
  attack: text("启动时间", "Attack"),
  release: text("释放时间", "Release"),
  reverbLevel: text("混响电平", "Reverb Level"),
  micDirectLevel: text("麦克风直达声电平", "Microphone Direct Level"),
  reverbPredelay: text("混响预延时", "Reverb Predelay"),
  reverbDecay: text("混响衰减时间", "Reverb Decay"),
  reverbLevelPhaseInversion: text("混响电平反相", "Reverb Level Phase Inversion"),
  micDirectLevelPhaseInversion: text("麦克风直达声反相", "Microphone Direct Phase Inversion"),
  echoLevel: text("回声电平", "Echo Level"),
  echoPredelay: text("回声预延时", "Echo Predelay"),
  echoDelayTime: text("回声延时时间", "Echo Delay Time"),
  echoRepeat: text("回声重复量", "Echo Repeat"),
  echoRightPredelay: text("右声道回声预延时", "Right Echo Predelay"),
  echoRightDelay: text("右声道回声延时差", "Right Echo Delay Offset"),
  echoLevelPhaseInversion: text("回声电平反相", "Echo Level Phase Inversion"),
  leftChannelVolume: text("左声道音量", "Left Channel Volume"),
  rightChannelVolume: text("右声道音量", "Right Channel Volume"),
  volume: text("音量", "Volume"),
  leftDelay: text("左声道延时", "Left Channel Delay"),
  rightDelay: text("右声道延时", "Right Channel Delay"),
  delay: text("延时", "Delay"),
  leftMute: text("左声道静音", "Left Channel Mute"),
  rightMute: text("右声道静音", "Right Channel Mute"),
  leftChannelVolumePhaseInversion: text("左声道反相", "Left Channel Phase Inversion"),
  rightChannelVolumePhaseInversion: text("右声道反相", "Right Channel Phase Inversion"),
  volumePhaseInversion: text("输出反相", "Output Phase Inversion"),
  musicLevel: text("音乐电平", "Music Level"),
  musicLevelPhaseInversion: text("音乐电平反相", "Music Level Phase Inversion")
};

const enumNames = {
  mode1: text("模式 1", "Mode 1"),
  mode2: text("模式 2", "Mode 2"),
  mode3: text("模式 3", "Mode 3"),
  Off: text("关闭", "Off"),
  Level1: text("等级 1", "Level 1"),
  Level2: text("等级 2", "Level 2"),
  Level3: text("等级 3", "Level 3"),
  Level4: text("等级 4", "Level 4"),
  Level5: text("等级 5", "Level 5"),
  Level6: text("等级 6", "Level 6"),
  BT: text("蓝牙", "Bluetooth"),
  UDISK: text("U盘", "USB Disk"),
  SPDIF: text("SPDIF", "SPDIF"),
  USB: text("USB", "USB"),
  AUX1: text("辅助输入 1", "AUX 1"),
  AUX2: text("辅助输入 2", "AUX 2"),
  HighPass: text("高通", "High Pass"),
  Peak: text("峰值", "Peak"),
  LowShelf: text("低架", "Low Shelf"),
  HighShelf: text("高架", "High Shelf"),
  LowPass: text("低通", "Low Pass")
};

const resourceSpecs = [
  { id: 100, categoryId: 1, key: "system.general", source: ["system"], name: text("系统设置", "System Settings") },
  { id: 200, categoryId: 2, key: "music.general", source: ["music"], name: text("音乐设置", "Music Settings") },
  { id: 210, categoryId: 2, key: "music.equalizer", source: ["music", "eq"], name: text("音乐均衡器", "Music Equalizer"), kind: "eq" },
  { id: 220, categoryId: 2, key: "music.noise_gate", source: ["music", "noise"], name: text("音乐噪声门", "Music Noise Gate") },
  { id: 300, categoryId: 3, key: "mic.general", source: ["mic"], name: text("麦克风设置", "Microphone Settings") },
  { id: 310, categoryId: 3, key: "mic.a_equalizer", source: ["mic", "micAEq", "eq"], name: text("麦克风 A 均衡器", "Microphone A Equalizer"), kind: "eq" },
  { id: 320, categoryId: 3, key: "mic.b_equalizer", source: ["mic", "micBEq", "eq"], name: text("麦克风 B 均衡器", "Microphone B Equalizer"), kind: "eq" },
  { id: 330, categoryId: 3, key: "mic.noise_gate", source: ["mic", "noise"], name: text("麦克风噪声门", "Microphone Noise Gate") },
  { id: 340, categoryId: 3, key: "mic.compressor", source: ["mic", "compressor"], name: text("麦克风压缩器", "Microphone Compressor") },
  { id: 400, categoryId: 4, key: "reverb.general", source: ["reverb"], name: text("混响设置", "Reverb Settings") },
  { id: 410, categoryId: 4, key: "reverb.equalizer", source: ["reverb", "eq"], name: text("混响均衡器", "Reverb Equalizer"), kind: "eq" },
  { id: 500, categoryId: 5, key: "echo.general", source: ["echo"], name: text("回声设置", "Echo Settings") },
  { id: 510, categoryId: 5, key: "echo.equalizer", source: ["echo", "eq"], name: text("回声均衡器", "Echo Equalizer"), kind: "eq" },
  { id: 600, categoryId: 6, key: "main_output.output", source: ["mainOutput", "output"], name: text("主输出", "Main Output") },
  { id: 610, categoryId: 6, key: "main_output.equalizer", source: ["mainOutput", "eq"], name: text("主输出均衡器", "Main Output Equalizer"), kind: "eq" },
  { id: 620, categoryId: 6, key: "main_output.mixer", source: ["mainOutput", "mixer"], name: text("主输出混音器", "Main Output Mixer") },
  { id: 630, categoryId: 6, key: "main_output.compressor", source: ["mainOutput", "compressor"], name: text("主输出压缩器", "Main Output Compressor") },
  { id: 700, categoryId: 7, key: "sub_output.output", source: ["subOutput", "output"], name: text("超低音输出", "Sub Output") },
  { id: 710, categoryId: 7, key: "sub_output.equalizer", source: ["subOutput", "eq"], name: text("超低音均衡器", "Sub Output Equalizer"), kind: "eq" },
  { id: 720, categoryId: 7, key: "sub_output.mixer", source: ["subOutput", "mixer"], name: text("超低音混音器", "Sub Output Mixer") },
  { id: 730, categoryId: 7, key: "sub_output.compressor", source: ["subOutput", "compressor"], name: text("超低音压缩器", "Sub Output Compressor") },
  { id: 800, categoryId: 8, key: "center.output", source: ["center", "output"], name: text("中置输出", "Center Output") },
  { id: 810, categoryId: 8, key: "center.equalizer", source: ["center", "eq"], name: text("中置均衡器", "Center Equalizer"), kind: "eq" },
  { id: 820, categoryId: 8, key: "center.mixer", source: ["center", "mixer"], name: text("中置混音器", "Center Mixer") },
  { id: 830, categoryId: 8, key: "center.compressor", source: ["center", "compressor"], name: text("中置压缩器", "Center Compressor") },
  { id: 900, categoryId: 9, key: "surround.output", source: ["surround", "output"], name: text("环绕输出", "Surround Output") },
  { id: 910, categoryId: 9, key: "surround.equalizer", source: ["surround", "eq"], name: text("环绕均衡器", "Surround Equalizer"), kind: "eq" },
  { id: 920, categoryId: 9, key: "surround.mixer", source: ["surround", "mixer"], name: text("环绕混音器", "Surround Mixer") },
  { id: 930, categoryId: 9, key: "surround.compressor", source: ["surround", "compressor"], name: text("环绕压缩器", "Surround Compressor") }
];

function getAtPath(object, parts) {
  return parts.reduce((value, key) => value[key], object);
}

function upperFirst(value) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function words(value) {
  return value
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function displayNameFor(key) {
  return parameterNames[key] ?? text(words(key), words(key));
}

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isMetadataKey(object, key) {
  if (key.endsWith("List")) return true;

  for (const prefix of ["min", "max", "step", "default"]) {
    if (!key.startsWith(prefix) || key.length === prefix.length) continue;
    const suffix = key.slice(prefix.length);
    const valueKey = suffix.charAt(0).toLowerCase() + suffix.slice(1);
    if (Object.hasOwn(object, valueKey)) return true;
  }

  return false;
}

function unitFor(key, minimum, maximum) {
  if (key === "micDetectionTime") return "s";
  if (/freq/i.test(key)) return "Hz";
  if (/(delay|time|attack|release|predelay|decay)/i.test(key)) return "ms";
  if (key === "musicPitch") return "semitone";
  if (/(threshold|gate|gain|bass|mid|treble)/i.test(key)) return "dB";
  if (/volume/i.test(key) && typeof minimum === "number" && minimum < 0) return "dB";
  if (/(level|repeat)/i.test(key)) return "%";
  return undefined;
}

function controlFor(key, value, minimum, maximum, hasOptions) {
  if (typeof value === "boolean") return "switch";
  if (hasOptions) return "select";
  if (key === "bleName") return "textField";
  if (typeof value === "number" && minimum !== undefined && maximum !== undefined) return "slider";
  if (typeof value === "number") return "numberField";
  return "textField";
}

function optionsFromStrings(values) {
  return values.map((key, value) => ({
    value,
    key,
    displayName: enumNames[key] ?? text(words(key), words(key))
  }));
}

function makeStandardParameters(object, categoryId) {
  const parameters = [];
  let nextId = 1;

  for (const [key, sourceValue] of Object.entries(object)) {
    if (isObject(sourceValue) || Array.isArray(sourceValue) || isMetadataKey(object, key)) continue;

    const suffix = upperFirst(key);
    const minimum = object[`min${suffix}`];
    const maximum = object[`max${suffix}`];
    const step = object[`step${suffix}`];
    let optionKeys;

    if (Array.isArray(object[`${key}List`])) optionKeys = object[`${key}List`];
    if (key === "currentModeIndex" && Array.isArray(object.modeList)) optionKeys = object.modeList;
    if (key === "micFBX" && Array.isArray(object.fbxModeList)) optionKeys = object.fbxModeList;

    const options = optionKeys ? optionsFromStrings(optionKeys) : undefined;
    const defaultValue = options
      ? typeof sourceValue === "number"
        ? sourceValue
        : Math.max(0, optionKeys.indexOf(sourceValue))
      : sourceValue;
    const parameter = {
      id: nextId++,
      key,
      displayName: displayNameFor(key),
      type: options
        ? "enum"
        : typeof sourceValue === "boolean"
          ? "bool"
          : typeof sourceValue === "number"
            ? Number.isInteger(sourceValue) && (step === undefined || Number.isInteger(step))
              ? "int"
              : "number"
            : "string",
      access: "readWrite",
      default: defaultValue,
      presettable: categoryId !== 1
    };

    if (minimum !== undefined) parameter.minimum = minimum;
    if (maximum !== undefined) parameter.maximum = maximum;
    if (step !== undefined) parameter.step = step;
    if (options) parameter.options = options;

    const unit = unitFor(key, minimum, maximum);
    if (unit) parameter.unit = unit;

    parameter.ui = {
      control: controlFor(key, sourceValue, minimum, maximum, Boolean(options))
    };
    if (/freq/i.test(key)) parameter.ui.scale = "logarithmic";

    parameters.push(parameter);
  }

  return parameters;
}

function makeEqParameters(eq, categoryId) {
  const parameters = [
    {
      id: 1,
      key: "bypass",
      displayName: displayNameFor("bypass"),
      type: "bool",
      access: "readWrite",
      default: eq.bypass,
      presettable: categoryId !== 1,
      ui: { control: "switch" }
    }
  ];

  for (const point of eq.point) {
    const band = point.index + 1;
    const baseId = 100 + point.index * 10;
    const typeKeys = point.index === 0
      ? eq.highPassTypeList
      : point.index === eq.point.length - 1
        ? eq.lowPassTypeList
        : eq.typeList;
    const typeOptions = optionsFromStrings(typeKeys);
    const defaultType = Math.max(0, typeKeys.indexOf(point.defaultType));
    const bandName = (zhCN, en) => text(`频段 ${band} ${zhCN}`, `Band ${band} ${en}`);

    parameters.push(
      {
        id: baseId,
        key: `band_${band}_type`,
        displayName: bandName("类型", "Type"),
        type: "enum",
        access: "readWrite",
        default: defaultType,
        options: typeOptions,
        presettable: true,
        ui: { control: "select" }
      },
      {
        id: baseId + 1,
        key: `band_${band}_frequency`,
        displayName: bandName("频率", "Frequency"),
        type: "int",
        access: "readWrite",
        default: point.defaultFreq,
        minimum: eq.minFreq,
        maximum: eq.maxFreq,
        step: eq.stepFreq,
        unit: "Hz",
        presettable: true,
        ui: { control: "slider", scale: "logarithmic" }
      },
      {
        id: baseId + 2,
        key: `band_${band}_gain`,
        displayName: bandName("增益", "Gain"),
        type: "number",
        access: "readWrite",
        default: point.defaultGain,
        minimum: eq.minGain,
        maximum: eq.maxGain,
        step: eq.stepGain,
        unit: "dB",
        presettable: true,
        ui: { control: "slider" }
      },
      {
        id: baseId + 3,
        key: `band_${band}_q`,
        displayName: bandName("Q 值", "Q"),
        type: "number",
        access: "readWrite",
        default: point.defaultQ,
        minimum: eq.minQ,
        maximum: eq.maxQ,
        step: eq.stepQ,
        presettable: true,
        ui: { control: "slider" }
      },
      {
        id: baseId + 4,
        key: `band_${band}_peak_q`,
        displayName: bandName("峰值 Q", "Peak Q"),
        type: "number",
        access: "readWrite",
        default: point.defaultPeakQ,
        minimum: eq.minPeakQ,
        maximum: eq.maxPeakQ,
        step: eq.stepPeakQ,
        presettable: true,
        ui: { control: "slider" }
      }
    );
  }

  return parameters;
}

const resources = resourceSpecs.map((spec) => {
  const object = getAtPath(source.db, spec.source);
  return {
    id: spec.id,
    key: spec.key,
    categoryId: spec.categoryId,
    displayName: spec.name,
    parameters: spec.kind === "eq"
      ? makeEqParameters(object, spec.categoryId)
      : makeStandardParameters(object, spec.categoryId)
  };
});

const pages = categories.map((category) => ({
  id: category.key,
  categoryId: category.id,
  route: `/${category.key.replaceAll("_", "-")}`,
  displayName: category.displayName,
  sections: resources
    .filter((resource) => resource.categoryId === category.id)
    .map((resource) => ({
      id: resource.key.replaceAll(".", "_"),
      displayName: resource.displayName,
      layout: resource.key.endsWith("equalizer") ? "equalizer" : "form",
      items: resource.parameters.map((parameter) => ({
        resourceId: resource.id,
        parameterId: parameter.id
      }))
    }))
}));

const schema = {
  format: "dcp-ui-schema",
  formatVersion: 1,
  profile: {
    key: source.deviceId.replaceAll(" ", "-"),
    sourceFirmwareVersion: source.firmwareVersion
  },
  languages: ["zh-CN", "en"],
  categories,
  resources,
  pages
};

const pretty = `${JSON.stringify(schema, null, 2)}\n`;
const compact = JSON.stringify(schema);
fs.writeFileSync(outputPath, pretty, "utf8");

const parameterCount = resources.reduce((sum, resource) => sum + resource.parameters.length, 0);
const itemCount = pages.reduce(
  (sum, page) => sum + page.sections.reduce((sectionSum, section) => sectionSum + section.items.length, 0),
  0
);

console.log(JSON.stringify({
  output: path.basename(outputPath),
  categories: categories.length,
  resources: resources.length,
  parameters: parameterCount,
  pageItems: itemCount,
  sourcePrettyBytes: Buffer.byteLength(sourceJson),
  sourceCompactBytes: Buffer.byteLength(JSON.stringify(source)),
  prettyBytes: Buffer.byteLength(pretty),
  compactBytes: Buffer.byteLength(compact),
  gzipBytes: zlib.gzipSync(compact, { level: 9 }).byteLength
}, null, 2));
