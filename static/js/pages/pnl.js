import { api } from "../api.js";
import { fmtNum } from "../chart.js";

export const PnlPanel = {
  name: "PnlPanel",
  data() {
    return { rows: [], settling: false };
  },
  async mounted() {
    await this.load();
  },
  template: `
  <section>
    <h2>盈亏日结</h2>
    <button :disabled="settling" @click="settle">生成当日日结</button>
    <div class="panel-grid" v-if="lastDedup">
      <div class="stat-card">
        <div class="label">日结去重口径</div>
        <div class="value">{{ lastDedup.去重口径 || lastDedup.口径 || '回执号' }}</div>
      </div>
      <div class="stat-card">
        <div class="label">成交笔数 去重/原始</div>
        <div class="value num">{{ lastDedup.成交笔数_去重 }} / {{ lastDedup.成交笔数_原始 }}</div>
      </div>
      <div class="stat-card">
        <div class="label">重复成交数</div>
        <div class="value num" :class="{ 'alert-warn': lastDedup.双计存在 }">{{ lastDedup.重复成交数 }}</div>
      </div>
      <div class="stat-card">
        <div class="label">日结去重状态</div>
        <div class="value" :class="lastDedup.双计存在 ? 'chip-bad' : 'chip-ok'">
          {{ lastDedup.双计存在 ? '计数双加' : '去重一致' }}
        </div>
      </div>
    </div>
    <table class="data-table" style="margin-top:0.75rem">
      <thead>
        <tr><th>交易日</th><th>实现盈亏</th><th>浮动盈亏</th><th>手续费(去重)</th><th>净盈亏</th><th>收盘权益</th><th>去重核对</th></tr>
      </thead>
      <tbody>
        <tr v-for="r in rows" :key="r.id">
          <td>{{ r.交易日 }}</td>
          <td class="num">{{ fmt(r.实现盈亏) }}</td>
          <td class="num">{{ fmt(r.浮动盈亏) }}</td>
          <td class="num">{{ fmt(r.手续费合计) }}</td>
          <td class="num">{{ fmt(r.净盈亏) }}</td>
          <td class="num">{{ fmt(r.收盘权益) }}</td>
          <td>
            <span v-if="r.去重核对" :class="r.去重核对.双计存在 ? 'chip-bad' : 'chip-ok'">
              {{ r.去重核对.成交笔数_去重 }}/{{ r.去重核对.成交笔数_原始 }}
            </span>
            <span v-else>—</span>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
  `,
  computed: {
    lastDedup() {
      const top = this.rows.find((r) => r.去重核对);
      return top ? top.去重核对 : null;
    },
  },
  methods: {
    fmt: fmtNum,
    async load() {
      const data = await api.pnlDaily();
      this.rows = data.items || [];
    },
    async settle() {
      this.settling = true;
      try {
        await api.pnlSettle();
        await this.load();
      } finally {
        this.settling = false;
      }
    },
  },
};