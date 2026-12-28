import { useEffect, useState } from 'react';
import { FileText, ShieldCheck, ScrollText, X } from 'lucide-react';

/** 文档版本：内容改动时必须同步升级，登录页会要求用户重新确认 */
export const LEGAL_VERSION = '2026.11.24';

export type LegalDocKey = 'terms' | 'privacy' | 'disclaimer';

interface LegalDoc {
  key: LegalDocKey;
  title: string;
  short: string;
  icon: typeof FileText;
  paragraphs: string[];
}

export const LEGAL_DOCS: LegalDoc[] = [
  {
    key: 'terms',
    title: '用户协议',
    short: '用户协议',
    icon: ScrollText,
    paragraphs: [
      '一、服务内容。本软件是一款运行在用户本人电脑上的求职效率辅助工具（软件授权），通过在本机浏览器中模拟用户本人的点击、输入等操作，帮助用户整理岗位、生成话术并发送招呼。本软件不是招聘服务，不代用户投递，也不代替用户作出任何求职决定。',
      '二、非官方声明。本软件由第三方独立开发，与 BOSS 直聘及其运营方、关联公司没有任何隶属、合作、授权或代理关系，也未获得其认可或背书。软件名称、界面中出现的第三方平台名称仅用于说明适用场景，相关商标归其权利人所有。',
      '三、账号与使用资格。用户应使用本人合法注册的账号登录第三方平台，并自行遵守该平台的用户协议、社区规则与隐私政策。用户不得将账号转借、出售或与他人共用；本软件按“一账号一设备”方式绑定，以保护账号安全。',
      '四、使用限制。用户不得利用本软件从事批量注册、养号、代他人运营、商业招聘、发布虚假信息、骚扰他人或其他违法违规活动；不得对本软件进行反向工程、破解、二次分发或出租。',
      '五、服务变更与中断。第三方平台的规则、页面结构与技术措施可能随时调整，本软件可能因此部分或全部功能失效。我方将尽合理努力修复与更新，但不承诺软件永久可用或与平台规则始终兼容。',
      '六、责任划分。因用户违反第三方平台规则、使用非本人账号、超频率使用或用于违规场景，导致账号被限制、封禁、数据异常或遭受其他损失的，由用户自行承担。因本软件自身缺陷给用户造成的直接损失，我方在法律规定范围内承担责任。',
      '七、协议更新。我方可能根据法律法规或产品变化更新本协议，重大变更会在软件内提示，用户继续使用即视为接受更新后的协议；不同意的，可停止使用并申请按售后政策处理。',
      '八、其他。本协议适用中华人民共和国法律，争议由软件提供方所在地有管辖权的人民法院处理。',
    ],
  },
  {
    key: 'privacy',
    title: '隐私政策',
    short: '隐私政策',
    icon: ShieldCheck,
    paragraphs: [
      '一、我们处理哪些信息。账号信息（登录账号、加密后的密码摘要、昵称）、软件授权信息（套餐、到期时间、每日额度用量）、设备信息（用于一账号一设备绑定的设备指纹与设备名称）、必要的运行日志（时间、错误码，不含简历与聊天正文）。',
      '二、简历与聊天内容。用户导入的简历、与招聘方的聊天记录、生成的话术内容默认仅保存在用户本机，不上传服务器。若某项功能确需上传（例如调用云端模型生成内容），仅在本次请求内处理，不落库保存。',
      '三、设备指纹的用途。为落实“一账号一设备”，我们会收集由本机硬件标识计算出的不可逆指纹（哈希值，不含原始硬件编号），仅用于登录校验与异常排查，不用于广告或对外提供。',
      '四、存储与安全。账号与用量数据存储于我方服务器，采取访问控制、加密传输等措施；本地数据保存在用户电脑的软件数据目录，用户可在软件内一键清除。',
      '五、保存期限。账号数据在账号有效期内保存，账号删除后 30 日内清除；日志类数据保存不超过 6 个月。',
      '六、共享与对外提供。除法律法规要求或取得用户单独同意外，我们不向第三方提供上述信息；不使用用户数据做训练、画像或商业分析。',
      '七、用户权利。用户可查询、更正账号信息，可申请导出或删除账号数据，可在软件内关闭非必要的数据上报。',
      '八、未成年人。本软件面向具备完全民事行为能力的求职者，不面向未满 14 周岁的未成年人。',
      '九、联系我们。隐私相关问题可通过软件内“关于/设置”页提供的联系方式与我们联系。',
    ],
  },
  {
    key: 'disclaimer',
    title: '免责声明',
    short: '免责声明',
    icon: FileText,
    paragraphs: [
      '1. 本软件为第三方独立开发的辅助工具，与 BOSS 直聘等第三方招聘平台及其运营方无任何关联，未获其授权、认可或合作。软件中出现的平台名称仅用于说明适用对象。',
      '2. 使用本软件可能触发第三方平台的风控机制，导致账号被限制功能、临时封禁或永久封禁。此类平台处置由平台依据其规则作出，相关后果由用户自行承担；我方不承诺任何形式的“防封”“解封”效果。',
      '3. 本软件按“现状”提供，不承诺投递数量、回复率、面试邀约或录用结果。职位匹配、沟通内容与最终录用由用户与招聘方自行决定。',
      '4. 用户应自行核对每条招呼内容与投递对象，对发送内容的真实性、合法性负责。因内容不当、重复骚扰或虚假信息引发的纠纷与处罚，由用户承担。',
      '5. 用户不得将本软件用于批量注册、代他人运营、商业招聘、数据抓取或任何违反法律法规与平台规则的场景。',
      '6. 因第三方平台改版、网络故障、操作系统或浏览器升级、用户设备异常等非我方原因导致的功能不可用或数据异常，我方不承担赔偿责任，但会尽合理努力协助恢复。',
      '7. 本软件不是招聘中介，不提供职业介绍、人力资源服务，不对用户的求职结果作出任何承诺。',
      '8. 本声明不免除我方因故意或重大过失、产品缺陷造成用户人身或财产损害时应承担的法定责任，也不免除我方在个人信息保护方面的法定义务。',
      '9. 用户勾选同意并登录使用，即表示已完整阅读并理解以上内容。',
    ],
  },
];

interface LegalDocModalProps {
  open: boolean;
  initial?: LegalDocKey;
  onClose: () => void;
  onAgree?: () => void;
}

export function LegalDocModal({ open, initial = 'terms', onClose, onAgree }: LegalDocModalProps) {
  const [active, setActive] = useState<LegalDocKey>(initial);

  useEffect(() => {
    if (open) setActive(initial);
  }, [open, initial]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  const doc = LEGAL_DOCS.find((d) => d.key === active) ?? LEGAL_DOCS[0];

  return (
    <div className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4" onClick={onClose}>
      <div
        className="w-full max-w-2xl max-h-[86vh] rounded-2xl border border-slate-700 bg-slate-900 flex flex-col overflow-hidden shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800">
          <div className="flex items-center gap-1">
            {LEGAL_DOCS.map((d) => (
              <button
                key={d.key}
                onClick={() => setActive(d.key)}
                className={`px-3 py-1.5 rounded-lg text-xs transition-colors ${
                  d.key === active
                    ? 'bg-sky-500/15 text-sky-600 dark:text-sky-300 font-medium'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
                }`}
              >
                {d.short}
              </button>
            ))}
          </div>
          <button
            onClick={onClose}
            className="w-8 h-8 rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800/60 flex items-center justify-center"
            title="关闭（Esc）"
          >
            <X size={16} />
          </button>
        </div>

        <div className="px-5 py-4 overflow-y-auto scrollbar-thin">
          <h2 className="text-base font-semibold text-slate-100 mb-1">{doc.title}</h2>
          <p className="text-[11px] text-slate-500 mb-4">版本 {LEGAL_VERSION}</p>
          <div className="space-y-3">
            {doc.paragraphs.map((p, i) => (
              <p key={i} className="text-xs text-slate-400 leading-relaxed">
                {p}
              </p>
            ))}
          </div>
        </div>

        <div className="px-5 py-3 border-t border-slate-800 flex items-center justify-between gap-3">
          <span className="text-[11px] text-slate-600">请完整阅读，登录即表示接受上述内容</span>
          {onAgree && (
            <button onClick={onAgree} className="btn-primary px-4 py-2 text-xs">
              我已阅读并同意
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
