/* global window */
(function () {
  const HELP = {
    feed: {
      title: "吊次遥测投喂说明",
      lines: [
        "值班员输入明文吊具遥测或 hex: 前缀十六进制。",
        "服务端先对载荷做 COBS，再按 SLIP 规则用 END/ESC 封帧。",
        "生成结果写入 telemetry_feeds，供沙箱试解与正式升册选择。",
        "若载荷内含 0xC0，必须在 SLIP 层转义为 DB DC，否则试解失败。",
        "COBS 层消除零字节，解码端以距离码还原原始字节序列。",
      ],
    },
    sandbox: {
      title: "填充帧沙箱说明",
      lines: [
        "沙箱只写入 sandbox_runs，不会直接改动正式吊次册。",
        "试解顺序：校验 SLIP 边界与转义，再对内层做 COBS 解码。",
        "十五刀探测接口一律返回 pending，用于后续缺陷题预埋。",
        "可把近期投喂的 stuffed_hex 载入文本框做往返比对。",
        "decode_ok 为 false 时，请到拒帧廊查看登记原因。",
      ],
    },
    formal: {
      title: "正式吊次册说明",
      lines: [
        "升册前要求帧版本已在 frame_versions 登记且 registered=1。",
        "升册会再次做往返 decode，失败则写入拒帧廊并中止。",
        "已确认序号只许往前：上电恢复后钉死在断电前最大号，不得回缩。",
        "恢复设想先落拒帧廊，核对通过才允许序号向前移动。",
        "恢复未完成（含恢复核对中/受阻）时，升册一律拒帧，序号原地不动。",
        "线速稳定板的恢复绿与此册读同一判定，三面缺一即假绿。",
      ],
    },
    refuse: {
      title: "拒帧廊说明",
      lines: [
        "展示所有被拒帧与 reason_code，禁止与正式册混读假绿。",
        "手动探测可把可疑帧登记入库，便于当班复盘。",
        "恢复设想先登记在此（recovery_pending_verify），核对通过前不推进正式序。",
        "recovery_check_fail 表示核对受阻；recovery_in_progress 表示恢复未完成时被拒升。",
        "种子数据含双 END 空帧样例，不计有效吊次。",
      ],
    },
    lineperf: {
      title: "线速稳定板说明",
      lines: [
        "按泊位录入实测 bps，与车道缺省预算比较。",
        "北岸干线默认预算 128kbps，南岸支线 96kbps，深槽 160kbps。",
        "stable 为 false 时 kit_green 必须为 false；整条泊位历史越阈后不再点齐套绿。",
        "聚合区展示均值、峰值与越阈次数，便于交接班阅读。",
        "恢复完成绿与正式吊次册同源：三面未同源一致即显示恢复未完成。",
      ],
    },
  };

  function renderHelp(key) {
    const block = HELP[key];
    if (!block) {
      return "";
    }
    const items = block.lines.map((l) => "<li>" + l + "</li>").join("");
    return (
      '<aside class="help-panel"><h4>' +
      block.title +
      "</h4><ul>" +
      items +
      "</ul></aside>"
    );
  }

  window.CobsquayHelp = { HELP, renderHelp };
})();