import { NextResponse } from 'next/server';
import { readCycleArtifact } from '@/lib/cycle-data';
import { buildAnalogResponse } from '@/lib/cycle-analog';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

// 多维评分与案例类比推演（SPEC-64 M0-A3）只读透传
// 数据源：40/cycle_predict.json（analog_assets / allocation_tilt / factors_now / case_library）
//        + 40/cycle_analog_backtest.json（V5 无前视滚动回测，用于披露 no_edge）
// 红线：grade_analog 无预测力 → 只能作历史比较描述；不返回绝对仓位/买卖动作/目标价；
//      缺失 → degraded 且不返回任何数值；前端零重算

export async function GET() {
  const predict = readCycleArtifact('cycle_predict.json');
  const backtest = readCycleArtifact('cycle_analog_backtest.json');
  const timeline = readCycleArtifact('allocation_timeline.json');
  return NextResponse.json(buildAnalogResponse(predict, backtest, timeline));
}
