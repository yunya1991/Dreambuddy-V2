'use client';

import { useEffect, useState } from 'react';
import { absTime, relTime } from './news-types';

/** 服务端与首次客户端渲染保持一致；挂载后再使用依赖当前时间的相对文案。 */
export function NewsTimestamp({ iso, absolute = false }: { iso?: string | null; absolute?: boolean }) {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const text = mounted ? (absolute ? absTime(iso) : relTime(iso)) : '--';
  return <span title={absTime(iso)} suppressHydrationWarning>{text}</span>;
}
