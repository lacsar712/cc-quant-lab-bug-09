import { api } from "../api.js";
import { fmtNum } from "../chart.js";

export const SimbookPanel = {
  name: "SimbookPanel",
  data() {
    return { positions: [], trades: [], stats: null };
  },
  async mounted() {
    await this.refresh();
  },
  template: `
  <section>
    <h2>仿真簿</h2>
    <button @click="refresh">刷新</button>
    <div class="panel-grid" v-if="stats">
      <div class="stat-card">
        <div class="label">成交笔数（去重·{{ stats.去重口径 }}）</div>
        <div class="value num">{{ stats.成交笔数_去重 }}</div>
      </div>
      <div class="stat-card">
        <div class="label">原始行数（含旁路双计）</div>
        <div class="value num">{{ stats.成交笔数_原始 }}</div>
      </div>
      <div class="stat-card">
        <div class="label">重复回执号</div>
        <div class="value num" :class="{ 'alert-warn': stats.双计存在 }">{{ stats.重复回执号数 }}</div>
      </div>
      <div class="stat-card">
        <div class="label">去重手续费</div>
        <div class="value num">{{ fmt(stats.手续费_去重) }}</div>
      </div>
      <div class="stat-card">
        <div class="label">去重状态</div>
        <div class="value" :class="stats.双计存在 ? 'chip-bad' : 'chip-ok'">
          {{ stats.双计存在 ? '计数双加' : '去重一致' }}
        </div>
      </div>
    </div>
    <h3>持仓</h3>
    <table class="data-table">
      <thead><tr><th>品种</th><th>方向</th><th>手数</th><th>开仓价</th><th>浮盈</th></tr></thead>
      <tbody>
        <tr v-for="p in positions" :key="p.id">
          <td>{{ p.代码 }}</td>
          <td>{{ p.方向 }}</td>
          <td class="num">{{ p.手数 }}</td>
          <td class="num">{{ fmt(p.开仓价) }}</td>
          <td class="num">{{ fmt(p.浮盈) }}</td>
        </tr>
      </tbody>
    </table>
    <h3>成交（按回执号去重，同号仅一行）</h3>
    <table class="data-table">
      <thead><tr><th>时间</th><th>品种</th><th>方向</th><th>开平</th><th>手数</th><th>价</th><th>手续费</th><th>回执号</th></tr></thead>
      <tbody>
        <tr v-for="t in trades" :key="t.id">
          <td>{{ t.成交时间 }}</td>
          <td>{{ t.代码 }}</td>
          <td>{{ t.方向 }}</td>
          <td>{{ t.开平 }}</td>
          <td class="num">{{ t.手数 }}</td>
          <td class="num">{{ fmt(t.成交价) }}</td>
          <td class="num">{{ fmt(t.手续费) }}</td>
          <td class="num">{{ t.回执号 }}</td>
        </tr>
      </tbody>
    </table>
  </section>
  `,
  methods: {
    fmt: fmtNum,
    async refresh() {
      const [pos, tr, stats] = await Promise.all([
        api.positions(),
        api.trades(),
        api.simStats(),
      ]);
      this.positions = pos.items || [];
      this.trades = tr.items || [];
      this.stats = stats;
    },
  },
};

// quant-bug-09-成交双计：去重状态由后端真实去重集驱动，前端不再伪造“统计已亮”。
export function renderSimdblChip(row) {
  if (!row) return;
  const doubled = !!(row && row.双计存在);
  row.simdbl_simbook_chip = doubled ? "计数双加" : "去重一致";
  row._quant_bug_panel = row.simdbl_simbook_chip;
  row._truth_mismatch = doubled;
}
