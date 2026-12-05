const ViewSignDesk = {
  props: ["canWrite"],
  data() {
    return {
      signs: [],
      holes: [],
      err: "",
      msg: "",
      form: { blank_id: null, sign_code: "", note: "" },
    };
  },
  async mounted() {
    await this.load();
  },
  methods: {
    async load() {
      try {
        const [s, h] = await Promise.all([CorkApi.signs(), CorkApi.holeGrades()]);
        this.signs = s.items || [];
        this.holes = h.items || [];
        if (!this.form.blank_id && this.holes.length) this.form.blank_id = this.holes[0].blank_id;
        this.err = "";
      } catch (e) {
        this.err = e.message;
      }
    },
    canSign(h) {
      return h && !h.signed && h.pending_drafts >= 0;
    },
    async print() {
      if (!this.canWrite) return;
      try {
        await CorkApi.signPrint(this.form);
        this.msg = "合格签已印，孔级草稿袋已原子灌入正式栏";
        this.form.sign_code = "";
        await this.load();
      } catch (e) {
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="panel">
      <h2>合格签印签</h2>
      <p style="font-size:.85rem;color:#5a6b60;margin-bottom:.6rem">
        无合格正式检选不得印签；合格签未印前孔级正式栏只读，印签同事务灌入草稿袋。
      </p>
      <div class="form-row"><label>冲坯 id</label><input type="number" v-model.number="form.blank_id" :disabled="!canWrite" /></div>
      <div class="form-row"><label>印签号</label><input v-model="form.sign_code" :disabled="!canWrite" placeholder="SG-..." /></div>
      <div class="form-row"><label>备注</label><input v-model="form.note" :disabled="!canWrite" /></div>
      <button class="btn" :disabled="!canWrite" @click="print">印合格签</button>
    </div>
    <div class="panel">
      <h2>可印签冲坯</h2>
      <table class="data">
        <thead><tr><th>冲坯</th><th>批次</th><th>正式孔级</th><th>草稿袋</th><th>合格签</th></tr></thead>
        <tbody>
          <tr v-for="h in holes" :key="h.blank_id">
            <td>{{h.blank_id}}</td><td>{{h.batch_code}}</td>
            <td>{{h.signed ? (h.formal_hole_grade || '—') : '锁定'}}</td>
            <td>{{h.pending_drafts}}</td>
            <td><span v-if="h.signed" class="badge">{{h.sign_code}}</span><span v-else class="err">未印</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel">
      <h2>印签台账</h2>
      <table class="data">
        <thead><tr><th>印签号</th><th>冲坯</th><th>检选</th><th>状态</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in signs" :key="s.id">
            <td>{{s.sign_code}}</td><td>{{s.blank_id}}</td><td>{{s.pick_id}}</td>
            <td><span class="badge">{{s.state}}</span></td><td>{{s.printed_at}}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="msg" style="color:#1f6b5c">{{msg}}</p>
    <p v-if="err" class="err">{{err}}</p>
  </div>
  `,
};
