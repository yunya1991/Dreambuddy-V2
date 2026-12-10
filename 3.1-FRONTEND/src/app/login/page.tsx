import { redirect } from 'next/navigation';

// 旧登录入口：统一跳转到动态渲染的 /signin。
// /login 曾被 CDN 以 s-maxage=31536000 缓存，重部署后旧 chunk 失效，
// 保留此重定向用于清理旧链接；新入口见 /signin。
export const dynamic = 'force-dynamic';

export default function LoginPage() {
  redirect('/signin');
}
