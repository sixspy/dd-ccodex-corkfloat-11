const ViewHoleDesk = {
  props: ["canWrite"],
  data() {
    return {
      holes: [],
      drafts: [],
      err: "",
      msg: "",
      draftForm: { blank_id: null, grade: "合格", note: "" },
      editForm: { blank_id: null, grade: "合格", version: 0, note: "" },
      sel: null,
    };
  },
  async mounted() {
    await this.load();
  },
  methods: {
    async load() {
      try {
        const h = await CorkApi.holeGrades();
        this.holes = h.items || [];
        if (!this.draftForm.blank_id && this.holes.length) this.select(this.holes[0]);
        this.err = "";
      } catch (e) {
        this.err = e.message;
      }
    },
    select(h) {
      this.sel = h;
      this.draftForm.blank_id = h.blank_id;
      this.editForm.blank_id = h.blank_id;
      this.editForm.version = h.hole_grade_version;
      this.drafts = h.drafts || [];
    },
    async submitDraft() {
      if (!this.canWrite) return;
      try {
        await CorkApi.holeDraft(this.draftForm);
        this.msg = "已入草稿袋；合格签未印，正式栏仍禁手改";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
    async submitEdit() {
      if (!this.canWrite) return;
      try {
        await CorkApi.holeEdit(this.editForm);
        this.msg = "正式孔级栏已改";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="panel">
      <h2>孔级栏</h2>
      <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">
        正式栏在合格签未印前只读；未印签的手改只能投草稿袋，由印签原子灌入。
      </p>
      <table class="data">
        <thead><tr><th>冲坯</th><th>批次</th><th>合格签</th><th>正式栏</th><th>草稿袋</th><th></th></tr></thead>
        <tbody>
          <tr v-for="h in holes" :key="h.blank_id">
            <td>{{h.blank_id}}</td><td>{{h.batch_code}}</td>
            <td><span v-if="h.signed" class="badge">{{h.sign_code}}</span><span v-else class="err">未印</span></td>
            <td>
              <code v-if="h.signed">{{h.formal_hole_grade || '—'}} · v{{h.hole_grade_version}}</code>
              <span v-else class="badge">只读·锁定</span>
            </td>
            <td>{{h.pending_drafts}}</td>
            <td><button class="btn ghost" @click="select(h)">选中</button></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="sel">
      <h2>冲坯 {{sel.blank_id}} · {{sel.batch_code}}</h2>
      <div class="stat"><span>合格签</span><strong>{{sel.signed ? sel.sign_code : '未印'}}</strong></div>
      <div class="stat"><span>正式孔级栏</span><strong>{{sel.signed ? (sel.formal_hole_grade || '—') : '锁定·禁手改'}}</strong></div>
      <div class="form-row" style="margin-top:.7rem"><label>手改等级（未印签入草稿袋）</label>
        <input v-model="draftForm.grade" :disabled="!canWrite" />
      </div>
      <button class="btn ghost" :disabled="!canWrite" @click="submitDraft">投草稿袋</button>
      <div class="form-row" style="margin-top:.8rem"><label>印签后直改正式栏（版本 v{{editForm.version}}）</label>
        <input v-model="editForm.grade" :disabled="!canWrite" />
      </div>
      <button class="btn" :disabled="!canWrite || !sel.signed" @click="submitEdit">改正式栏</button>
    </div>
    <div class="panel">
      <h2>草稿袋</h2>
      <table class="data">
        <thead><tr><th>id</th><th>等级</th><th>状态</th><th>投袋人</th><th>灌签</th></tr></thead>
        <tbody>
          <tr v-for="d in drafts" :key="d.id">
            <td>{{d.id}}</td><td>{{d.grade}}</td><td><span class="badge">{{d.state}}</span></td>
            <td>{{d.operator}}</td><td>{{d.sign_id || '—'}}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="msg" style="color:#1f6b5c">{{msg}}</p>
    <p v-if="err" class="err">{{err}}</p>
  </div>
  `,
};
