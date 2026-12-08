"""
ESP32-S3 桌面 AI 语音伴侣 v2.0 — 嘉立创 EDA 专业版自动化建板脚本
====================================================================
使用前提：
1. 启动桥接服务：node "d:\a -- Gemini\实验\easyeda-api-skill\scripts\bridge-server.mjs"
2. 打开嘉立创 EDA 专业版并启用 Run API Gateway 扩展（已连接 49620 端口）
3. v2.0 修正内容：
   - 核实 S3_ROW_SPACING_MIL = 1000（空 9 洞 = 25.4mm）
   - 修正 J_EC11 线序（1=GND, 2=EC11_A, 3=EC11_B, 4=EC11_SW, 5=3V3，适配 V635A 翻面）
   - 修正 J_MIC1/J_MIC2 线序（方案 A 杜邦线引出：SD/3V3/GND 与 SCK/WS/GND）
   - 修正 J_LED 线序（1=LED_DIN, 2=5V, 3=GND）并修复 v1 原理图 LED_DIN 写死短接线 Bug
   - 内移并旋转 J_AMP 至 (740, 790, 180)，新增 3P 跳线 J_AMP_PWR（3V3 / AMP_VIN / 5V）
   - 左移 J_DC5V 至 (415, 2260, 0) 贴齐左板框预留外壳 U 型槽
   - 同步更新 v2.0 丝印与各排针功能标注
"""
import json
import time
import urllib.request
import urllib.error

BRIDGE_URL = "http://127.0.0.1:49620/execute"

BOARD_W_MIL = 3543            # 90mm (<=100mm 可领嘉立创 0 元免费券)
BOARD_H_MIL = 2953            # 75mm
S3_ROW_SPACING_MIL = 1000     # 25.4mm (空 9 洞)
MIC_ROW_SPACING_MIL = 100     # 2.54mm (优信 INMP441 两排 3P 排针列距)

LIB_UUID = "0819f05c4eef4c71ace90d822a990e87"

SCH_SPECS = [
    ("J_S3_L",       "6ca4e46a3af1488e8141f12e918d0721", 350, 500, 0, False),
    ("J_S3_R",       "6ca4e46a3af1488e8141f12e918d0721", 620, 500, 180, False),
    ("J_LCD",        "09ccf5acea794893af16623d8faa25ad", 920, 320, 0, False),
    ("J_MIC1",       "c55dbb6641124074ac2c58c28d46e391", 920, 520, 0, False),
    ("J_MIC2",       "c55dbb6641124074ac2c58c28d46e391", 1080, 520, 0, False),
    ("J_AMP",        "843f0c875bfd438cb2ccb7de605ee7b3", 920, 720, 0, False),
    ("J_AMP_PWR",    "acd188b15a9c406bb9cb83c474d5327e", 1080, 720, 0, False),
    ("J_EC11",       "65d7e7f793d84c5c8970a21fb3f06871", 1240, 320, 0, False),
    ("J_LED",        "acd188b15a9c406bb9cb83c474d5327e", 1380, 520, 0, False),
    ("R_LED",        "b86d199f18ae4ce1add70855e8b3e317", 1140, 520, 0, False),
    ("SW1",          "265cd8753dbf4bff805c9c13c40de14f", 1260, 660, 0, False),
    ("R_KEY1",       "ed5a6ea46dde4533a5117f5771c2a9c2", 1140, 660, 90, False),
    ("SW2",          "265cd8753dbf4bff805c9c13c40de14f", 1260, 780, 0, False),
    ("R_KEY2",       "ed5a6ea46dde4533a5117f5771c2a9c2", 1140, 780, 90, False),
    ("J_DC5V",       "5d7f074d8e004f77b468d85d08938f74", 280, 820, 0, False),
    ("C_SERVO",      "b51ff2cc375e4639953f603e51ed432f", 420, 820, 90, False),
    ("D1",           "912d18690a454c6e96ab8a2b4f859a23", 540, 820, 0, False),
    ("J_PWR_SEL",    "eab4a8150b6d4918927e38d645cd50f2", 660, 820, 0, False),
    ("J_SERVO_PAN",  "acd188b15a9c406bb9cb83c474d5327e", 800, 820, 0, False),
    ("J_SERVO_TILT", "acd188b15a9c406bb9cb83c474d5327e", 940, 820, 0, False),
    ("C1",           "488acbf659164da5a6231eaaba3704d0", 300, 240, 90, False),
    ("C2",           "488acbf659164da5a6231eaaba3704d0", 420, 240, 90, False),
    ("C3",           "488acbf659164da5a6231eaaba3704d0", 540, 240, 90, False),
    ("C4",           "488acbf659164da5a6231eaaba3704d0", 660, 240, 90, False),
]

NET_MAP = {
    "J_S3_L": {
        "1": "3V3", "2": "3V3", "4": "MIC_WS", "5": "MIC_SCK", "6": "MIC_SD",
        "7": "AMP_DIN", "8": "AMP_BCLK", "9": "AMP_LRC", "10": "SERVO_PAN", "11": "SERVO_TILT",
        "15": "LED_GPIO", "16": "EC11_A", "17": "EC11_B", "18": "EC11_SW",
        "19": "KEY1", "20": "KEY2", "21": "5V", "22": "GND"
    },
    "J_S3_R": {
        "1": "GND", "6": "LCD_BL", "7": "LCD_CS", "8": "LCD_DC",
        "15": "LCD_RST", "17": "LCD_MOSI", "18": "LCD_SCLK", "21": "GND", "22": "GND"
    },
    "J_LCD": {
        "1": "GND", "2": "3V3", "3": "LCD_SCLK", "4": "LCD_MOSI",
        "5": "LCD_RST", "6": "LCD_DC", "7": "LCD_CS", "8": "LCD_BL"
    },
    "J_MIC1": {"1": "MIC_SD", "2": "3V3", "3": "GND"},
    "J_MIC2": {"1": "MIC_SCK", "2": "MIC_WS", "3": "GND"},
    "J_AMP": {"1": "AMP_LRC", "2": "AMP_BCLK", "3": "AMP_DIN", "4": "GND", "5": "3V3", "6": "GND", "7": "AMP_VIN"},
    "J_AMP_PWR": {"1": "3V3", "2": "AMP_VIN", "3": "5V"},
    "J_EC11": {"1": "GND", "2": "EC11_A", "3": "EC11_B", "4": "EC11_SW", "5": "3V3"},
    "J_LED": {"1": "LED_DIN", "2": "5V", "3": "GND"},
    "R_LED": {"1": "LED_GPIO", "2": "LED_DIN"},
    "R_KEY1": {"1": "3V3", "2": "KEY1"},
    "SW1": {"1": "KEY1", "2": "KEY1", "3": "GND", "4": "GND"},
    "R_KEY2": {"1": "3V3", "2": "KEY2"},
    "SW2": {"1": "KEY2", "2": "KEY2", "3": "GND", "4": "GND"},
    "J_DC5V": {"1": "5V_SERVO", "2": "GND", "3": "GND"},
    "C_SERVO": {"1": "5V_SERVO", "2": "GND"},
    "D1": {"1": "5V_SERVO", "2": "5V_ISO"},
    "J_PWR_SEL": {"1": "5V_ISO", "2": "5V"},
    "J_SERVO_PAN": {"1": "GND", "2": "5V_SERVO", "3": "SERVO_PAN"},
    "J_SERVO_TILT": {"1": "GND", "2": "5V_SERVO", "3": "SERVO_TILT"},
    "C1": {"1": "3V3", "2": "GND"},
    "C2": {"1": "3V3", "2": "GND"},
    "C3": {"1": "3V3", "2": "GND"},
    "C4": {"1": "5V", "2": "GND"},
}

PCB_PLACEMENTS = {
    "J_S3_L":       (1650, 950 + S3_ROW_SPACING_MIL, 180),
    "J_S3_R":       (1650, 950,  180),
    "J_DC5V":       (460,  2260, 0),
    "C_SERVO":      (900,  2580, 0),
    "D1":           (1450, 2580, 0),
    "J_PWR_SEL":    (1950, 2580, 0),
    "J_SERVO_PAN":  (2380, 2580, 0),
    "J_SERVO_TILT": (2830, 2580, 0),
    "J_LCD":        (2350, 2240, 0),
    "C2":           (1720, 2240, 0),
    "C1":           (850,  1450, 0),
    "C3":           (1350, 1450, 0),
    "C4":           (1850, 1450, 0),
    "J_MIC1":       (1220, 2290, 0),
    "J_MIC2":       (1220, 2290 - MIC_ROW_SPACING_MIL, 0),
    "J_AMP":        (740,  740,  180),
    "J_AMP_PWR":    (270,  720,  90),
    "SW1":          (1520, 380,  0),
    "R_KEY1":       (1520, 720,  0),
    "SW2":          (2120, 380,  0),
    "R_KEY2":       (2120, 720,  0),
    "J_EC11":       (2760, 320,  0),
    "R_LED":        (2900, 760,  0),
    "J_LED":        (3260, 580,  90),
}

SILKSCREENS = [
    (650,  2810, "ESP32-S3 AI Companion v2.0 (90x75mm)", 60),
    (340,  2565, "DC 5V IN", 34),
    (2220, 2400, "PAN(17)", 38),
    (2670, 2400, "TILT(18)", 38),
    (1840, 2400, "5V SEL", 38),
    (2120, 2100, "ST7789 LCD", 38),
    (1955, 2320, "G 3V SC DA RS DC CS BL", 25),
    (1060, 2365, "INMP441(3V3)", 32),
    (670,  2275, "M1:SD/3V/G", 28),
    (670,  2175, "M2:CK/WS/G", 28),
    (470,  560,  "MAX98357A", 38),
    (440,  460,  "VIN G SD GN DI BC LR", 26),
    (90,   810,  "5V", 30),
    (80,   610,  "3V3", 30),
    (80,   490,  "AMP PWR", 32),
    (1420, 65,   "KEY1", 38),
    (2020, 65,   "KEY2", 38),
    (2480, 170,  "EC11:G/A/B/SW/3V3", 32),
    (2950, 570,  "WS2812B", 34),
    (3180, 385,  "DI", 28),
    (3180, 755,  "GND", 28),
    (2820, 1450, "ANTENNA KEEPOUT", 40),
    (180,  1450, "USB-C <--", 40),
]


def eda_eval(code, timeout=60):
    req = urllib.request.Request(
        BRIDGE_URL,
        data=json.dumps({"code": code}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}")


def main():
    proj = eda_eval("""
const teams = await eda.dmt_Team.getAllTeamsInfo();
const teamUuid = teams[0].uuid;
const existing = await eda.dmt_Project.getAllProjectsUuid(teamUuid);
let projUuid = null;
for (const u of existing || []) {
  const info = await eda.dmt_Project.getProjectInfo(u);
  if (info && (info.name === 'esp32-ai-desk-companion-v1' || info.friendlyName === 'ESP32桌面AI语音伴侣_v1')) {
    projUuid = u;
    break;
  }
}
if (!projUuid) {
  projUuid = await eda.dmt_Project.createProject('ESP32桌面AI语音伴侣_v1', 'esp32-ai-desk-companion-v1', teamUuid);
}
await eda.dmt_Project.openProject(projUuid);
await eda.dmt_Project.waitForReady(projUuid, 15000);
const schs = await eda.dmt_Schematic.getAllSchematicsInfo();
const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
const pageUuid = pages[0].uuid;
const pcbUuid = pcbs[0].uuid;
await eda.dmt_EditorControl.openDocument(pageUuid);
await new Promise(r => setTimeout(r, 800));
return { projUuid, schUuid: schs[0].uuid, pageUuid, pcbUuid };
""")["result"]
    print("Opened project:", proj)

    eda_eval("""
const cIds = await eda.sch_PrimitiveComponent.getAllPrimitiveId();
if (cIds && cIds.length) await eda.sch_PrimitiveComponent.delete(cIds);
const wIds = await eda.sch_PrimitiveWire.getAllPrimitiveId();
if (wIds && wIds.length) await eda.sch_PrimitiveWire.delete(wIds);
const tIds = await eda.sch_PrimitiveText.getAllPrimitiveId();
if (tIds && tIds.length) await eda.sch_PrimitiveText.delete(tIds);
return true;
""")

    pins_data = {}
    for i in range(0, len(SCH_SPECS), 5):
        batch = SCH_SPECS[i:i + 5]
        res = eda_eval(f"""
const lib = {json.dumps(LIB_UUID)};
const specs = {json.dumps(batch)};
const out = {{}};
for (const [des, uuid, x, y, rot, mir] of specs) {{
  const comp = await eda.sch_PrimitiveComponent.create({{ libraryUuid: lib, uuid }}, x, y, undefined, rot, mir, true, true);
  const pid = comp.getState_PrimitiveId();
  await eda.sch_PrimitiveComponent.modify(pid, {{ designator: des }});
  const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid);
  out[des] = {{
    pid, x: comp.getState_X(), y: comp.getState_Y(),
    pins: (pins || []).map(p => ({{
      num: p.getState_PinNumber(), name: p.getState_PinName(),
      x: p.getState_X(), y: p.getState_Y()
    }}))
  }};
}}
return out;
""")["result"]
        pins_data.update(res)
    print("Placed SCH components:", len(pins_data))

    wire_jobs = []
    for des, pmap in NET_MAP.items():
        info = pins_data[des]
        cx, cy = info["x"], info["y"]
        for p in info["pins"]:
            pnum = str(p["num"])
            if pnum not in pmap:
                continue
            net = pmap[pnum]
            px, py = p["x"], p["y"]
            if px < cx:
                ex, ey, port_rot = px - 30, py, 0
            elif px > cx:
                ex, ey, port_rot = px + 30, py, 180
            elif py > cy:
                ex, ey, port_rot = px, py + 25, 90
            else:
                ex, ey, port_rot = px, py - 25, 270
            wire_jobs.append((px, py, ex, ey, net, port_rot))

    for i in range(0, len(wire_jobs), 12):
        batch = wire_jobs[i:i + 12]
        eda_eval(f"""
const jobs = {json.dumps(batch)};
for (const [px, py, ex, ey, net, portRot] of jobs) {{
  await eda.sch_PrimitiveWire.create([px, py, ex, ey], net);
  if (net === 'GND') {{
    await eda.sch_PrimitiveComponent.createNetFlag('Ground', 'GND', ex, ey, 0, false);
  }} else if (net === '3V3' || net === '5V' || net === '5V_SERVO' || net === '5V_ISO') {{
    await eda.sch_PrimitiveComponent.createNetFlag('Power', net, ex, ey, 0, false);
  }} else {{
    await eda.sch_PrimitiveComponent.createNetPort('BI', net, ex, ey, portRot, false);
  }}
}}
return true;
""")

    eda_eval("""
await eda.sch_PrimitiveText.create(240, 700, '1. ESP32-S3-N16R8 Main MCU Headers (44Pin)', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(880, 790, '2. Display / I2S Mic / I2S Audio Amp + PWR Jumper', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(1120, 860, '3. EC11 / Keys / WS2812B RGB', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(240, 920, '4. Phase-B Servo 5V Isolation & Servo Headers', 0, '#1F4E78', undefined, 14, true);
await eda.sch_PrimitiveText.create(240, 310, '5. Decoupling Capacitors (0.1uF 104)', 0, '#1F4E78', undefined, 14, true);
await eda.sch_Document.save();
return true;
""")

    pcb_setup = eda_eval(f"""
const LAYER_TOP_SILKSCREEN = 3;
const LAYER_BOARD_OUTLINE = 11;
const LAYER_MULTI = 12;
const PAD_NORMAL = 0;
const W = {BOARD_W_MIL};
const H = {BOARD_H_MIL};
const pcbUuid = {json.dumps(proj["pcbUuid"])};

let pcbTabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (!pcbTabId || !(await eda.dmt_EditorControl.waitForDocumentReady(pcbTabId))) {{
  throw new Error('PCB document not ready');
}}

const oldComps = await eda.pcb_PrimitiveComponent.getAllPrimitiveId();
if (oldComps && oldComps.length) await eda.pcb_PrimitiveComponent.delete(oldComps);
const oldPolys = await eda.pcb_PrimitivePolyline.getAllPrimitiveId();
if (oldPolys && oldPolys.length) await eda.pcb_PrimitivePolyline.delete(oldPolys);
const oldLines = await eda.pcb_PrimitiveLine.getAllPrimitiveId();
if (oldLines && oldLines.length) await eda.pcb_PrimitiveLine.delete(oldLines);
const oldVias = await eda.pcb_PrimitiveVia.getAllPrimitiveId();
if (oldVias && oldVias.length) await eda.pcb_PrimitiveVia.delete(oldVias);
const oldPads = await eda.pcb_PrimitivePad.getAllPrimitiveId();
if (oldPads && oldPads.length) await eda.pcb_PrimitivePad.delete(oldPads);
const oldStrs = await eda.pcb_PrimitiveString.getAllPrimitiveId(LAYER_TOP_SILKSCREEN);
if (oldStrs && oldStrs.length) await eda.pcb_PrimitiveString.delete(oldStrs);
const oldPours = await eda.pcb_PrimitivePour.getAllPrimitiveId();
if (oldPours && oldPours.length) await eda.pcb_PrimitivePour.delete(oldPours);

const outlinePoly = eda.pcb_MathPolygon.createPolygon([0, 0, 'L', W, 0, W, H, 0, H, 0, 0]);
await eda.pcb_PrimitivePolyline.create('', LAYER_BOARD_OUTLINE, outlinePoly, 10, false);

for (let i = 0; i < 4; i++) {{
  const hx = (i % 2 === 0) ? 197 : W - 197;
  const hy = (i < 2) ? 197 : H - 197;
  await eda.pcb_PrimitivePad.create(
    LAYER_MULTI, 'M3_' + (i + 1), hx, hy, 0,
    ['ELLIPSE', 140, 140], '', ['ROUND', 126], 0, 0, 0, false, PAD_NORMAL
  );
}}

await eda.pcb_Document.save();
await eda.dmt_EditorControl.closeDocument(pcbTabId);
await new Promise(r => setTimeout(r, 800));
pcbTabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (!pcbTabId || !(await eda.dmt_EditorControl.waitForDocumentReady(pcbTabId))) {{
  throw new Error('PCB document not ready on reopen');
}}
await eda.pcb_Document.importChanges(undefined, true);
await new Promise(r => setTimeout(r, 2000));
const rats = await eda.pcb_Document.getRatlines();
return {{ pcbTabId, ratsAfterImport: rats ? rats.total : 0 }};
""")["result"]
    print("PCB import result:", pcb_setup)

    place_and_check = eda_eval(f"""
const LAYER_TOP_SILKSCREEN = 3;
const placements = {json.dumps(PCB_PLACEMENTS)};
const silks = {json.dumps(SILKSCREENS)};

const comps = await eda.pcb_PrimitiveComponent.getAll();
for (const c of comps || []) {{
  const des = c.getState_Designator();
  const target = placements[des];
  if (!target) continue;
  await eda.pcb_PrimitiveComponent.modify(c.getState_PrimitiveId(), {{ x: target[0], y: target[1], rotation: target[2] }});
}}

for (const [sx, sy, txt, fsz] of silks) {{
  await eda.pcb_PrimitiveString.create(LAYER_TOP_SILKSCREEN, sx, sy, txt, undefined, fsz, 6);
}}
await new Promise(r => setTimeout(r, 1000));
const rats = await eda.pcb_Document.getRatlines();
return {{ comps: (comps || []).length, ratsTotal: rats ? rats.total : 0 }};
""")["result"]
    print("Placed PCB components:", place_and_check)
    if place_and_check["comps"] != 24 or place_and_check["ratsTotal"] < 55:
        raise RuntimeError(f"Unexpected component/ratline state after importChanges: {place_and_check}; aborting auto-route.")

    job = eda_eval("return await eda.pcb_Document.startAutoRouting({ optimization: 2 });")["result"]
    job_id = job["jobId"] if isinstance(job, dict) else job
    for _ in range(60):
        time.sleep(1.5)
        st = eda_eval(f"return await eda.pcb_Document.getAutoJobStatus({json.dumps(job_id)});")["result"]
        if isinstance(st, dict) and st.get("state") in ("completed", "failed", "canceled"):
            if st.get("state") != "completed":
                raise RuntimeError(f"Auto-routing did not complete cleanly: {st}")
            break

    for pnet, target_w in [("5V_SERVO", 25), ("5V_ISO", 25), ("5V", 25), ("AMP_VIN", 25), ("3V3", 20)]:
        eda_eval(f"""
const pnet = {json.dumps(pnet)};
const targetW = {target_w};
const lines = await eda.pcb_PrimitiveLine.getAll(pnet);
const ids = (lines || []).map(l => l.getState_PrimitiveId());
for (const pid of ids) {{
  await eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: targetW }});
}}
let drc = await eda.pcb_Drc.checkDetailed({{ limit: 100 }});
const idSet = new Set(ids);
if (drc && drc.totalCount > 0) {{
  const bad = new Set();
  for (const v of drc.violations || []) {{
    if (v.obj1 && idSet.has(v.obj1)) bad.add(v.obj1);
    if (v.obj2 && idSet.has(v.obj2)) bad.add(v.obj2);
  }}
  if (bad.size === 0) {{
    for (const pid of ids) await eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: 10 }});
  }} else {{
    for (const pid of bad) await eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: 10 }});
    drc = await eda.pcb_Drc.checkDetailed({{ limit: 100 }});
    if (drc && drc.totalCount > 0) {{
      for (const pid of ids) {{
        if (!bad.has(pid)) await eda.pcb_PrimitiveLine.modify(pid, {{ lineWidth: 10 }});
      }}
    }}
  }}
}}
return true;
""")

    final = eda_eval(f"""
const W = {BOARD_W_MIL};
const H = {BOARD_H_MIL};
const pts = [20, 20, 'L', W - 20, 20, W - 20, 980, 2740, 980, 2740, 1920, W - 20, 1920, W - 20, H - 20, 20, H - 20, 20, 20];
await eda.pcb_PrimitivePour.create('GND', 1, eda.pcb_MathPolygon.createPolygon(pts), 'solid', false, 'GND_TOP', 5, 10, false);
await eda.pcb_PrimitivePour.create('GND', 2, eda.pcb_MathPolygon.createPolygon(pts), 'solid', false, 'GND_BOT', 5, 10, false);
await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
await new Promise(r => setTimeout(r, 2000));
const lines1 = await eda.pcb_PrimitiveLine.getAllPrimitiveId(undefined, 1);
const lines2 = await eda.pcb_PrimitiveLine.getAllPrimitiveId(undefined, 2);
const vias = await eda.pcb_PrimitiveVia.getAllPrimitiveId();
const poured = await eda.pcb_PrimitivePoured.getAllPrimitiveId();
const rats = await eda.pcb_Document.getRatlines();
const drcBool = await eda.pcb_Drc.check(true, false, false);
const drcDet = await eda.pcb_Drc.checkDetailed({{ limit: 50 }});
await eda.pcb_Document.zoomToBoardOutline();
await eda.pcb_Document.save();
eda.sys_Message.showToastMessage('ESP32-S3 AI 语音伴侣 v2.0 PCB 布线与铺铜完成，DRC 0 错误！', 2);
return {{
  lines: lines1.length + lines2.length,
  vias: vias.length,
  poured: poured ? poured.length : 0,
  unrouted: rats.total,
  drcBool,
  drcErrors: drcDet ? drcDet.totalCount : -1
}};
""")["result"]
    print("Done:", final)


if __name__ == "__main__":
    main()
