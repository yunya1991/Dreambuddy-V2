'use client';

import { Suspense } from 'react';
import { ValuationDashboard } from '@/components/features/valuation/ValuationDashboard';

export default function ValuationPage() {
  return (
    <Suspense fallback={<div className="p-6 text-xs text-slate-500">加载中…</div>}>
      <ValuationDashboard />
    </Suspense>
  );
}
