/* global Vue */
(function () {
  const { defineComponent } = Vue;

  const LoginView = defineComponent({
    name: "LoginView",
    props: ["api"],
    emits: ["login", "toast"],
    data() {
      return {
        username: "quay01",
        password: "quay01",
        loading: false,
        health: null,
      };
    },
    mounted() {
      this.api.health().then((h) => (this.health = h)).catch(() => {});
    },
    methods: {
      async submit() {
        this.loading = true;
        try {
          const user = await this.api.login(this.username, this.password);
          this.$emit("login", user);
        } catch (e) {
          this.$emit("toast", e.message || "登录失败");
        } finally {
          this.loading = false;
        }
      },
    },
    template: `
    <section class="panel login-panel">
      <h1>码头值班登录</h1>
      <p class="muted">账号 quay01 / quay01 · COBS/SLIP 填充帧遥测</p>
      <form class="form-grid" @submit.prevent="submit">
        <label>值班账号<input v-model="username" autocomplete="username" /></label>
        <label>口令<input v-model="password" type="password" autocomplete="current-password" /></label>
        <button class="primary" :disabled="loading">{{ loading ? '校验中…' : '进入控制台' }}</button>
      </form>
      <p class="footnote" v-if="health">服务状态 {{ health.status }} · 库 {{ health.db }}</p>
    </section>`,
  });

  const FeedView = defineComponent({
    name: "FeedView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        berths: [],
        feeds: [],
        form: { berth_id: 1, hoist_label: "HOIST-01", payload: "QCARGO-吊具姿态|北岸|序列001" },
        lastResult: null,
      };
    },
    async mounted() {
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          const b = await this.api.berths();
          this.berths = b.items || [];
          if (this.berths.length && !this.form.berth_id) {
            this.form.berth_id = this.berths[0].id;
          }
          const f = await this.api.feeds();
          this.feeds = f.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async submitFeed() {
        try {
          const res = await this.api.feed({
            berth_id: Number(this.form.berth_id),
            hoist_label: this.form.hoist_label,
            payload: this.form.payload,
          });
          this.lastResult = res;
          this.$emit("toast", res.ok ? "投喂成功，已生成 SLIP 帧" : "投喂失败");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    computed: {
      helpHtml() {
        return window.CobsquayHelp ? window.CobsquayHelp.renderHelp("feed") : "";
      },
    },
    template: `
    <section class="split">
      <div class="panel">
        <h2>吊次遥测投喂</h2>
        <p class="muted">明文载荷经 COBS 再 SLIP 封帧，供沙箱试解与正式升册。</p>
        <form class="form-grid" @submit.prevent="submitFeed">
          <label>泊位
            <select v-model="form.berth_id">
              <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
            </select>
          </label>
          <label>吊具标号<input v-model="form.hoist_label" /></label>
          <label>载荷文本<textarea v-model="form.payload" rows="4"></textarea></label>
          <button class="primary">生成填充帧并入库</button>
        </form>
        <div v-if="lastResult && lastResult.ok" class="result-card">
          <h3>最近帧摘要</h3>
          <p>feed #{{ lastResult.feed_id }} · 长 {{ lastResult.stuffed_len }} 字节</p>
          <pre class="hex">{{ lastResult.stuffed_hex }}</pre>
        </div>
        <div v-html="helpHtml"></div>
      </div>
      <div class="panel table-panel">
        <h3>近期投喂</h3>
        <table>
          <thead><tr><th>ID</th><th>泊位</th><th>吊具</th><th>预览</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="row in feeds" :key="row.id">
              <td>{{ row.id }}</td><td>{{ row.berth_code }}</td><td>{{ row.hoist_label }}</td>
              <td class="mono">{{ row.payload_preview }}</td><td>{{ row.created_at }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>`,
  });

  const SandboxView = defineComponent({
    name: "SandboxView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        feeds: [],
        frameHex: "",
        feedId: null,
        result: null,
        cuts: [],
      };
    },
    async mounted() {
      try {
        const f = await this.api.feeds();
        this.feeds = f.items || [];
        if (this.feeds[0]) {
          this.feedId = this.feeds[0].id;
          this.frameHex = this.feeds[0].stuffed_hex;
        }
        const c = await this.api.cuts();
        this.cuts = c.items || [];
      } catch (e) {
        this.$emit("toast", e.message);
      }
    },
    methods: {
      pickFeed(id) {
        const row = this.feeds.find((x) => x.id === id);
        if (row) this.frameHex = row.stuffed_hex;
      },
      async runDecode() {
        try {
          this.result = await this.api.sandbox({ frame_hex: this.frameHex, feed_id: this.feedId });
          this.$emit("toast", this.result.decode_ok ? "沙箱试解通过" : "试解失败，见详情");
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probeCut(id) {
        try {
          const r = await this.api.cutProbe(id, { frame_hex: this.frameHex });
          this.$emit("toast", "刀" + id + " → " + r.status);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>填充帧沙箱</h2>
      <p class="muted">在此试解 SLIP+COBS，不写正式吊次册；十五刀探测返回 pending。</p>
      <div class="sandbox-grid">
        <label>关联投喂
          <select v-model="feedId" @change="pickFeed(Number(feedId))">
            <option v-for="f in feeds" :key="f.id" :value="f.id">#{{ f.id }} {{ f.hoist_label }}</option>
          </select>
        </label>
        <label>帧十六进制<textarea v-model="frameHex" rows="6" class="mono"></textarea></label>
        <button class="primary" @click="runDecode">试解帧</button>
      </div>
      <div v-if="result" class="result-card" :class="{ ok: result.decode_ok, bad: !result.decode_ok }">
        <h3>试解结果</h3>
        <p>通过：{{ result.decode_ok ? '是' : '否' }}</p>
        <p v-if="result.slip_error">SLIP：{{ result.slip_error }}</p>
        <p v-if="result.cobs_error">COBS：{{ result.cobs_error }}</p>
        <p v-if="result.roundtrip">往返载荷 {{ result.roundtrip.payload_hex }}</p>
      </div>
      <div class="cuts-grid">
        <button v-for="c in cuts" :key="c.cut_id" class="ghost" @click="probeCut(c.cut_id)">
          刀{{ c.cut_id }} {{ c.title }}
        </button>
      </div>
    </section>`,
  });

  const FormalView = defineComponent({
    name: "FormalView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        items: [],
        feedId: "",
        versionId: 1,
        berths: [],
        berthId: 2,
        recovery: null,
        journal: null,
        busy: false,
      };
    },
    async mounted() {
      try {
        const b = await this.api.berths();
        this.berths = b.items || [];
        if (!this.berthId && this.berths.length) this.berthId = this.berths[0].id;
      } catch (e) {
        this.$emit("toast", e.message);
      }
      await this.load();
    },
    methods: {
      async load() {
        try {
          const res = await this.api.formalList(this.berthId);
          this.items = res.items || [];
          await this.refreshRecovery();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async refreshRecovery() {
        try {
          this.recovery = await this.api.recoveryState(this.berthId);
          this.journal = await this.api.journalView(this.berthId);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async switchBerth() {
        await this.load();
      },
      async commit() {
        try {
          const res = await this.api.formalCommit({
            feed_id: Number(this.feedId),
            frame_version_id: Number(this.versionId),
          });
          this.$emit("toast", res.ok ? "已写入正式册 序" + res.sequence_no : res.error || "失败");
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async startRecovery() {
        this.busy = true;
        try {
          const res = await this.api.recoveryStart({ berth_id: Number(this.berthId) });
          this.$emit("toast", res.ok ? "恢复起手：已确认序钉死" : res.detail || res.error);
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        } finally {
          this.busy = false;
        }
      },
      async verifyRecovery() {
        this.busy = true;
        try {
          const res = await this.api.recoveryVerify({ berth_id: Number(this.berthId) });
          this.$emit(
            "toast",
            res.ok ? "核对通过，补行 " + res.repaired : "核对受阻：" + (res.failures || []).join("；")
          );
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        } finally {
          this.busy = false;
        }
      },
      async resumeRecovery() {
        try {
          const res = await this.api.recoveryResume({ berth_id: Number(this.berthId) });
          this.$emit(
            "toast",
            res.ok ? "续新允许，下一序 " + res.next_seq : "未齐套，续新被拒"
          );
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    computed: {
      facetRows() {
        if (!this.recovery) return [];
        const f = this.recovery.facets || {};
        return [
          { name: "确认序面", ok: f.confirmed_seq && f.confirmed_seq.ok, text: this.recovery ? "钉死序 " + this.recovery.pinned_seq + " · 下一序 " + this.recovery.next_seq : "" },
          { name: "旧行覆盖面", ok: f.old_rows && f.old_rows.ok, text: f.old_rows ? (f.old_rows.ok ? "旧正式行未被改写" : "冲突 " + ((f.old_rows.conflicts || []).length + (f.old_rows.impostors || []).length) + " 处") : "" },
          { name: "恢复齐套面", ok: f.completeness && f.completeness.ok, text: f.completeness ? (f.completeness.ok ? "日志与正式册齐套" : "缺行 " + (f.completeness.missing || []).length + " · 半行 " + ((f.completeness.torn_lines || 0) + (f.completeness.corrupt_lines || 0))) : "" },
        ];
      },
    },
    template: `
    <section class="split">
      <div class="panel">
        <h2>正式吊次册</h2>
        <p class="muted">仅 decode 通过且版本已登记之投喂可升册。恢复未完成前正式序不前进。</p>
        <div class="inline-form">
          <select v-model="berthId" @change="switchBerth">
            <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
          </select>
          <label>投喂 ID<input v-model="feedId" /></label>
          <label>帧版本<input v-model="versionId" type="number" min="1" /></label>
          <button class="primary" @click="commit">确认升册</button>
          <button class="ghost" @click="load">刷新</button>
        </div>
        <table>
          <thead><tr><th>序</th><th>泊位</th><th>吊具</th><th>版本</th><th>载荷</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="row in items" :key="row.id">
              <td>{{ row.sequence_no }}</td>
              <td>{{ row.berth_code }}</td>
              <td>{{ row.hoist_label }}</td>
              <td>{{ row.version_label }}</td>
              <td class="mono">{{ row.payload_hex }}</td>
              <td>{{ row.committed_at }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="panel recovery-panel" v-if="recovery">
        <h3>吊次日志恢复 · {{ recovery.status_label }}</h3>
        <p class="muted">
          会话 {{ recovery.case_id }} · 已确认序钉死在
          <strong>{{ recovery.pinned_seq }}</strong>，下一序 {{ recovery.next_seq }}。
        </p>
        <div class="recovery-badge" :class="recovery.green ? 'ok' : 'warn'">{{ recovery.recovery_badge }}</div>
        <table class="facet-table">
          <thead><tr><th>面</th><th>判定</th><th>依据</th></tr></thead>
          <tbody>
            <tr v-for="f in facetRows" :key="f.name">
              <td>{{ f.name }}</td>
              <td><span :class="['pill', f.ok ? 'ok' : 'warn']">{{ f.ok ? '一致' : '未一致' }}</span></td>
              <td>{{ f.text }}</td>
            </tr>
          </tbody>
        </table>
        <div class="inline-form">
          <button class="primary" :disabled="busy" @click="startRecovery">恢复起手（钉死已确认序）</button>
          <button :disabled="busy" @click="verifyRecovery">核对并补齐</button>
          <button class="ghost" @click="resumeRecovery">续新允许校验</button>
        </div>
        <p class="footnote" v-if="journal">
          日志 {{ journal.path }} · 已确认 {{ journal.confirmed_max }} · 半行 {{ journal.torn_lines }} · 坏行 {{ journal.corrupt_lines }}
        </p>
      </div>
    </section>`,
  });

  const RefuseView = defineComponent({
    name: "RefuseView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], summary: {}, probeHex: "c0c0" };
    },
    async mounted() {
      await this.reload();
    },
    methods: {
      async reload() {
        try {
          const res = await this.api.refuseList();
          this.items = res.items || [];
          this.summary = res.summary || {};
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probe() {
        try {
          await this.api.refuseProbe({ frame_hex: this.probeHex, source: "ui" });
          this.$emit("toast", "已探测帧");
          await this.reload();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      label(code) {
        const map = {
          recovery_pending_verify: "恢复设想·待核对",
          recovery_check_fail: "恢复核对受阻",
          recovery_in_progress: "恢复未完成·拒升",
        };
        return map[code] || null;
      },
    },
    template: `
    <section class="panel">
      <h2>拒帧廊</h2>
      <p class="muted">展示被拒帧与原因，禁止与正式册混读假绿。恢复设想先在此登记，核对通过前正式序不推进。</p>
      <p>累计 {{ summary.total || 0 }} 条</p>
      <div class="inline-form">
        <input v-model="probeHex" class="mono wide" />
        <button @click="probe">探测并登记</button>
      </div>
      <table>
        <thead><tr><th>来源</th><th>原因</th><th>说明</th><th>帧</th></tr></thead>
        <tbody>
          <tr v-for="row in items" :key="row.id">
            <td>{{ row.source }}</td>
            <td><span class="pill bad">{{ label(row.reason_code) || row.display_status }}</span></td>
            <td>{{ row.reason_text }}</td>
            <td class="mono small">{{ row.frame_hex }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  const LinePerfView = defineComponent({
    name: "LinePerfView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        board: { samples: [], aggregate: {} },
        form: { berth_id: 1, bps: 110000, budget_bps: 128000 },
        berths: [],
        recovery: null,
        berthId: 2,
      };
    },
    async mounted() {
      try {
        const b = await this.api.berths();
        this.berths = b.items || [];
        if (this.berths.length) {
          this.berthId = this.berths[1] ? this.berths[1].id : this.berths[0].id;
          this.form.berth_id = this.berthId;
        }
      } catch (e) {
        /* ignore */
      }
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          this.board = await this.api.lineBoard(this.berthId);
          this.recovery = this.board.recovery || null;
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async switchBerth() {
        this.form.berth_id = this.berthId;
        await this.refresh();
      },
      async sample() {
        try {
          await this.api.lineSample({
            berth_id: Number(this.form.berth_id),
            bps: Number(this.form.bps),
            budget_bps: Number(this.form.budget_bps),
          });
          this.$emit("toast", "已记录线速采样");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>线速稳定板</h2>
      <p class="muted">对比预算线速与实测，越阈不得标齐套绿；恢复完成绿与正式册同源判定。</p>
      <div class="inline-form">
        <select v-model="berthId" @change="switchBerth">
          <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
        </select>
        <span v-if="recovery" :class="['pill', recovery.green ? 'ok' : 'warn']">{{ recovery.recovery_badge }}</span>
        <span v-if="recovery" class="muted">钉死序 {{ recovery.pinned_seq }} · 下一序 {{ recovery.next_seq }}</span>
      </div>
      <div class="recovery-card" v-if="recovery" :class="recovery.green ? 'ok' : 'warn'">
        <h3>{{ recovery.green ? '恢复完成（三面同源一致）' : '恢复未完成（禁止显示假绿）' }}</h3>
        <ul class="facet-list">
          <li v-for="f in [recovery.facets.confirmed_seq, recovery.facets.old_rows, recovery.facets.completeness]" :key="f.facet">
            <span :class="['pill', f.ok ? 'ok' : 'warn']">{{ f.facet }}</span>
            {{ f.ok ? '一致' : '未一致' }}
          </li>
        </ul>
      </div>
      <div class="stats">
        <div class="stat">均值 {{ Number(board.aggregate.avg_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">峰值 {{ Number(board.aggregate.peak_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">越阈次数 {{ board.aggregate.over_count || 0 }}</div>
      </div>
      <div class="inline-form">
        <select v-model="form.berth_id">
          <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }}</option>
        </select>
        <input v-model="form.bps" type="number" placeholder="实测 bps" />
        <input v-model="form.budget_bps" type="number" placeholder="预算 bps" />
        <button class="primary" @click="sample">录入采样</button>
      </div>
      <table>
        <thead><tr><th>泊位</th><th>实测</th><th>预算</th><th>稳定</th><th>齐套</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in board.samples" :key="s.id">
            <td>{{ s.berth_code }}</td>
            <td>{{ s.bps }}</td>
            <td>{{ s.budget_bps }}</td>
            <td>{{ s.stable_label }}</td>
            <td><span :class="['pill', s.kit_green && s.stable ? 'ok' : 'warn']">{{ s.kit_label }}</span></td>
            <td>{{ s.sampled_at }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  window.CobsquayViews = {
    LoginView,
    FeedView,
    SandboxView,
    FormalView,
    RefuseView,
    LinePerfView,
  };
})();