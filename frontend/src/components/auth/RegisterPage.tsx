import { useEffect, useState } from 'react';
import { ArrowLeft, Check, Copy, ExternalLink, Link2, MessageCircle, Users, X, ZoomIn } from 'lucide-react';

const XIANYU_TITLE = '我在闲鱼发布了【BOOS海投ai助手】#退坑回血便宜出！#';
const XIANYU_URL = 'https://p.goofish.com/p/kJZ53zVH';
const XIANYU_LINK = `${XIANYU_TITLE} ${XIANYU_URL}`;
const POSTER = './qrcode/xianyu.jpg';

interface RegisterPageProps {
  onBack: () => void;
}

function copyText(text: string): boolean {
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

export function RegisterPage({ onBack }: RegisterPageProps) {
  const [copied, setCopied] = useState(false);
  const [zoomed, setZoomed] = useState(false);

  useEffect(() => {
    if (!zoomed) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setZoomed(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [zoomed]);

  const handleOpen = async () => {
    const bridge = (window as any).autoresume;
    if (bridge?.openExternal) {
      try {
        const res = await bridge.openExternal(XIANYU_URL);
        if (res?.ok !== false) return;
      } catch {
        /* 回落到 window.open */
      }
    }
    window.open(XIANYU_URL, '_blank', 'noopener,noreferrer');
  };

  const handleCopy = async () => {
    let ok = false;
    if (navigator.clipboard) {
      try {
        await navigator.clipboard.writeText(XIANYU_LINK);
        ok = true;
      } catch {
        ok = copyText(XIANYU_LINK);
      }
    } else {
      ok = copyText(XIANYU_LINK);
    }
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="h-full overflow-y-auto scrollbar-thin" style={{ background: '#0f172a' }}>
      <div className="w-full max-w-3xl mx-auto px-4 py-8">
        <div className="flex items-center gap-3 mb-6">
          <button
            onClick={onBack}
            className="w-9 h-9 rounded-lg border border-slate-700 flex items-center justify-center text-slate-400 hover:text-slate-200 hover:border-slate-500 transition-colors"
            style={{ background: '#0b1220' }}
            title="返回登录"
          >
            <ArrowLeft size={17} />
          </button>
          <div>
            <h1 className="text-2xl font-bold text-slate-100">注册账号</h1>
            <p className="text-sm text-slate-500 mt-0.5">扫码下单后联系我们开通，也可按下方其他方式注册</p>
          </div>
        </div>

        <div className="card p-4 mb-4">
          <div className="flex items-start justify-between gap-3 mb-3">
            <div>
              <div className="text-base font-semibold text-slate-100 flex items-center gap-2">
                扫码下单开通
                <span className="text-[11px] font-medium px-2 py-0.5 rounded-md bg-amber-400/15 text-amber-300 border border-amber-400/30">
                  推荐
                </span>
              </div>
              <p className="text-xs text-slate-500 mt-1">闲鱼 App 扫一扫，或在微信内长按识别二维码</p>
            </div>
            <div className="text-right shrink-0">
              <div className="text-2xl font-bold text-rose-400 leading-none">￥15</div>
              <div className="text-[11px] text-slate-500 mt-1">开通费用</div>
            </div>
          </div>

          <div
            role="button"
            tabIndex={0}
            onClick={() => setZoomed(true)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') setZoomed(true);
            }}
            className="relative w-full rounded-xl overflow-hidden bg-white cursor-zoom-in group outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
            title="点击放大查看"
          >
            <img
              src={POSTER}
              alt="闲鱼扫码下单"
              className="block w-full h-auto select-none"
              draggable={false}
            />
            <div className="absolute right-3 bottom-3 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-black/55 text-[11px] text-white backdrop-blur-sm opacity-90 group-hover:opacity-100 transition-opacity">
              <ZoomIn size={13} />
              点击放大
            </div>
          </div>

          <p className="text-xs text-slate-500 mt-3 leading-relaxed">
            付款后请把订单截图发到抖音群，或在公众号后台私信，我们会为你开通账号并发送登录信息。
          </p>
        </div>

        <div className="flex items-center gap-3 mb-4 mt-6">
          <span className="text-xs text-slate-500 shrink-0">其他注册方式</span>
          <span className="h-px flex-1 bg-slate-800" />
        </div>

        <div className="card p-4 mb-4 flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-amber-400/15 flex items-center justify-center shrink-0">
            <Link2 size={18} className="text-amber-300" />
          </div>
          <div className="flex-1 min-w-0">
            <div className="text-xs text-slate-500 mb-1">闲鱼商品链接</div>
            <div className="text-sm text-slate-200 font-medium leading-relaxed break-all select-all">
              {XIANYU_TITLE}
            </div>
            <button
              onClick={handleOpen}
              className="mt-1 inline-flex items-center gap-1 text-sm font-medium text-amber-300 hover:text-amber-200 underline underline-offset-2 decoration-amber-400/60 hover:decoration-amber-300 transition-colors"
              title="在浏览器中打开"
            >
              {XIANYU_URL}
              <ExternalLink size={13} className="shrink-0" />
            </button>
            <div className="text-[11px] text-slate-500 mt-1">点击链接会在系统浏览器打开商品页</div>
          </div>
          <button
            onClick={handleCopy}
            className="shrink-0 inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-700 text-xs text-slate-300 hover:border-amber-400 hover:text-amber-300 transition-colors"
            style={{ background: '#0b1220' }}
          >
            {copied ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
            {copied ? '已复制' : '复制链接'}
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div className="card p-5 flex flex-col items-center text-center">
            <img
              src="./qrcode/douyin.png"
              alt="抖音二维码"
              className="w-44 h-44 object-contain rounded-lg bg-white p-1.5 mb-3"
            />
            <div className="text-sm font-semibold text-slate-200 mb-1.5 flex items-center gap-1.5">
              <Users size={15} className="text-slate-400" />
              抖音二维码
            </div>
            <p className="text-xs text-slate-500 leading-relaxed">
              抖音群二维码，进群联系群主即可注册
            </p>
          </div>

          <div className="card p-5 flex flex-col items-center text-center">
            <img
              src="./qrcode/gongzhonghao.png"
              alt="公众号二维码"
              className="w-44 h-44 object-contain rounded-lg bg-white p-1.5 mb-3"
            />
            <div className="text-sm font-semibold text-slate-200 mb-1.5 flex items-center gap-1.5">
              <MessageCircle size={15} className="text-slate-400" />
              公众号二维码
            </div>
            <p className="text-xs text-slate-500 leading-relaxed">
              微信扫码关注公众号，在公众号后台私信即可注册
            </p>
          </div>
        </div>

        <div className="card p-4 mt-4 space-y-2.5">
          <div className="flex gap-2.5">
            <span className="shrink-0 w-5 h-5 rounded-md bg-sky-500/15 text-sky-400 text-xs font-bold flex items-center justify-center">1</span>
            <p className="text-xs text-slate-400 leading-relaxed">
              方式一：点击上方黄色链接，会在系统浏览器打开闲鱼商品页（也可点「复制链接」粘贴到手机闲鱼 App）下单，付款后联系群主开通账号
            </p>
          </div>
          <div className="flex gap-2.5">
            <span className="shrink-0 w-5 h-5 rounded-md bg-emerald-500/15 text-emerald-400 text-xs font-bold flex items-center justify-center">2</span>
            <p className="text-xs text-slate-400 leading-relaxed">
              方式二：微信扫码关注公众号，在公众号后台直接私信注册
            </p>
          </div>
        </div>
      </div>

      {zoomed && (
        <div
          className="fixed inset-0 z-50 bg-black/90 flex items-center justify-center p-3 cursor-zoom-out"
          onClick={() => setZoomed(false)}
        >
          <img
            src={POSTER}
            alt="闲鱼扫码下单（放大）"
            className="max-h-full max-w-full object-contain select-none"
            draggable={false}
          />
          <button
            onClick={() => setZoomed(false)}
            className="absolute top-4 right-4 w-9 h-9 rounded-lg bg-white/10 border border-white/20 text-white flex items-center justify-center hover:bg-white/20 transition-colors"
            title="关闭（Esc）"
          >
            <X size={18} />
          </button>
        </div>
      )}
    </div>
  );
}
