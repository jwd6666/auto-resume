import type { ReactNode } from 'react';
import { Bot } from 'lucide-react';
import { PageHeader } from '../common/PageHeader';

interface Props {
  userAccount?: string | null;
  actions?: ReactNode;
}

export function WelcomeBanner({ userAccount, actions }: Props) {
  const hour = new Date().getHours();
  const greeting = hour < 6 ? '凌晨好' : hour < 12 ? '早上好' : hour < 18 ? '下午好' : '晚上好';

  return (
    <PageHeader
      icon={<Bot size={24} />}
      accent="teal"
      title={`${greeting}，${userAccount || '求职者'}`}
      subtitle="智能触达每一次机会，让 AI 帮你高效沟通，收获更多优质回复"
      actions={actions}
      className="!mb-0"
    />
  );
}
