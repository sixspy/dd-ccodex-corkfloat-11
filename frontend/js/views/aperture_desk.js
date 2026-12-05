const ViewApertureDesk = {
  props: ["canWrite"],
  data() {
    return {
      picks: [],
      holes: [],
      err: "",
      msg: "",
      pd: {
        pick_code: "",
        blank_id: null,
        target_mm: 24,
        measured_mm: 24.02,
        ovality_pct: 0.5,
      },
      sg: { blank_id: null, grade: "合格", note: "" },
      sgEdit: { blank_id: null, grade: "合格", version: 0 },
      sign: { blank_id: null, sign_code: "" },
    };
  },
  async mounted() {
    await this.load();
  },
  methods: {
    async load() {
      try {
        const [p, h] = await Promise.all([CorkApi.picks(), CorkApi.holeGrades()]);
        this.picks = p.items || [];
        this.holes = h.items || [];
        if (!this.sg.blank_id && this.holes.length) this.syncGradeForm(this.holes[0]);
        this.err = "";
      } catch (e) {
        this.err = e.message;
      }
    },
    holeOf(id) {
      return this.holes.find((h) => h.blank_id === id) || null;
    },
    syncGradeForm(h) {
      if (!h) return;
      this.sg.blank_id = h.blank_id;
      this.sign.blank_id = h.blank_id;
      this.sgEdit.blank_id = h.blank_id;
      this.sgEdit.version = h.hole_grade_version;
    },
    async submitHoleDraft() {
      if (!this.canWrite) return;
      try {
        await CorkApi.holeDraft(this.sg);
        this.msg = "孔级手改值已入草稿袋（正式栏仍锁定）";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
    async printSign() {
      if (!this.canWrite) return;
      try {
        await CorkApi.signPrint(this.sign);
        this.msg = "合格签已印，草稿袋已原子灌入正式孔级栏";
        this.sign.sign_code = "";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
    async editFormal() {
      if (!this.canWrite) return;
      try {
        await CorkApi.holeEdit({
          blank_id: this.sgEdit.blank_id,
          grade: this.sgEdit.grade,
          expected_version: this.sgEdit.version,
        });
        this.msg = "正式孔级栏已改（带版本校验）";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
    async draftPick() {
      if (!this.canWrite) return;
      try {
        await CorkApi.pickDraft({ ...this.pd });
        this.msg = "检选草稿已记";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
    async formal(id) {
      if (!this.canWrite) return;
      try {
        await CorkApi.pickFormal(id);
        this.msg = "已升正式检选";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="panel">
      <h2>孔级栏 · 合格签</h2>
      <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">
        合格签未印前，孔级正式栏只读；手改值仅进草稿袋，印签时原子灌入正式栏。
      </p>
      <table class="data">
        <thead><tr><th>冲坯</th><th>批次</th><th>合格签</th><th>正式孔级栏</th><th>草稿袋</th><th>状态</th></tr></thead>
        <tbody>
          <tr v-for="h in holes" :key="h.blank_id">
            <td>{{h.blank_id}}</td><td>{{h.batch_code}}</td>
            <td><span v-if="h.signed" class="badge">{{h.sign_code}}</span><span v-else class="err">未印</span></td>
            <td>
              <code v-if="h.signed">{{h.formal_hole_grade || '—'}}</code>
              <span v-else class="badge">锁定</span>
            </td>
            <td>{{h.pending_drafts}}</td>
            <td>
              <span v-if="h.formal_locked" class="badge">禁手改</span>
              <span v-else class="badge">可手改 v{{h.hole_grade_version}}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="form-row" style="margin-top:.7rem"><label>选定冲坯 id</label>
        <input type="number" v-model.number="sg.blank_id" :disabled="!canWrite" />
      </div>
      <div class="form-row"><label>手改等级（进草稿袋）</label>
        <input v-model="sg.grade" :disabled="!canWrite" placeholder="合格 / 一级 / 特级" />
      </div>
      <button class="btn ghost" :disabled="!canWrite" @click="submitHoleDraft">投草稿袋</button>
    </div>
    <div class="panel">
      <h2>印签与改栏</h2>
      <div class="form-row"><label>印签冲坯 id / 印签号</label>
        <input type="number" v-model.number="sign.blank_id" :disabled="!canWrite" />
        <input v-model="sign.sign_code" :disabled="!canWrite" placeholder="SG-..." style="margin-top:.3rem" />
      </div>
      <button class="btn" :disabled="!canWrite" @click="printSign">印合格签并灌入孔级栏</button>
      <div class="form-row" style="margin-top:.8rem"><label>印签后手改正式栏（须带当前版本）</label>
        <input type="number" v-model.number="sgEdit.blank_id" :disabled="!canWrite" />
        <input v-model="sgEdit.grade" :disabled="!canWrite" placeholder="等级" style="margin-top:.3rem" />
        <input type="number" v-model.number="sgEdit.version" :disabled="!canWrite" placeholder="版本 v" style="margin-top:.3rem" />
      </div>
      <button class="btn ghost" :disabled="!canWrite" @click="editFormal">改正式孔级栏</button>
    </div>
    <div class="panel">
      <h2>孔径检选</h2>
      <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">未浮选封存不得升正式；光学仪空桩未接通禁止用缓存顶替。</p>
      <div class="form-row"><label>检选号</label><input v-model="pd.pick_code" :disabled="!canWrite" /></div>
      <div class="form-row"><label>冲坯 id</label><input type="number" v-model.number="pd.blank_id" :disabled="!canWrite" /></div>
      <div class="form-row"><label>目标孔径 mm</label><input type="number" step="0.01" v-model.number="pd.target_mm" :disabled="!canWrite" /></div>
      <div class="form-row"><label>实测 mm</label><input type="number" step="0.01" v-model.number="pd.measured_mm" :disabled="!canWrite" /></div>
      <div class="form-row"><label>椭圆度 %</label><input type="number" step="0.1" v-model.number="pd.ovality_pct" :disabled="!canWrite" /></div>
      <button class="btn" :disabled="!canWrite" @click="draftPick">记检选草稿</button>
    </div>
    <div class="panel">
      <h2>检选台账</h2>
      <table class="data">
        <thead><tr><th>单号</th><th>冲坯</th><th>模式</th><th>等级</th><th></th></tr></thead>
        <tbody>
          <tr v-for="p in picks" :key="p.id">
            <td>{{p.pick_code}}</td><td>{{p.blank_id}}</td><td>{{p.mode}}</td><td>{{p.grade}}</td>
            <td>
              <button v-if="p.mode==='草稿'" class="btn ghost" :disabled="!canWrite" @click="formal(p.id)">升正式</button>
              <span v-else class="badge">正式</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="msg" style="color:#1f6b5c">{{msg}}</p>
    <p v-if="err" class="err">{{err}}</p>
  </div>
  `,
};
