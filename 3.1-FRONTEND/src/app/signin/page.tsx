import LoginClient from './LoginClient';

// 登录页必须动态渲染：静态预渲染会被 CDN 长期缓存，
// 重新部署后旧 HTML 引用已删除的 chunk，导致登录页打不开。
export const dynamic = 'force-dynamic';

export default function SignInPage() {
  return <LoginClient />;
}
