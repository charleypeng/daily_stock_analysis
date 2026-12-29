import type { UiLanguage } from '../i18n/uiText';
import { agentLabel } from '../types/agentRuntime';

export const agentLabels = {
  zh: {
    backend: '选择 Agent', mode: '分析模式', roles: '角色分工', inherit: '跟随主 Agent',
    reset: '恢复服务默认值', unavailable: '不可用', default: '默认',
    limit: '外部进程并发上限', shared: '外部 Agent 会收到所需上下文和工具结果。请先登录对应账号，分角色调用可能产生多次费用。',
    single: '单 Agent', quick: '快速', standard: '标准', full: '完整', specialist: '专家',
    technical: '技术面', intel: '情报', risk: '风控', decision: '决策', expert: '策略专家',
    one: '一个 Agent 完成分析',
  },
  en: {
    backend: 'Choose agent', mode: 'Analysis mode', roles: 'Assign roles', inherit: 'Use main agent',
    reset: 'Restore server defaults', unavailable: 'Unavailable', default: 'Default',
    limit: 'Concurrent CLI limit', shared: 'External agents receive the required context and tool results. Sign in first. Multiple roles may incur multiple charges.',
    single: 'Single', quick: 'Quick', standard: 'Standard', full: 'Full', specialist: 'Experts',
    technical: 'Technical', intel: 'Intelligence', risk: 'Risk', decision: 'Decision', expert: 'Strategy experts',
    one: 'One agent handles the analysis',
  },
};

export function stageName(stage: string, language: UiLanguage) {
  const labels = agentLabels[language];
  if (stage === 'technical' || stage === 'intel' || stage === 'risk' || stage === 'decision') return labels[stage];
  return stage;
}

export function compactAgentName(backend: string, language: UiLanguage) {
  if (backend === 'dsh_cli') return 'dsh';
  return agentLabel(backend, language === 'zh' ? '默认模型' : 'Default model');
}

export const stageSucceeded = (status?: string) =>
  !status || ['completed', 'success', 'succeeded', 'done'].includes(status.trim().toLowerCase());

export function agentFailureHint(code: string | undefined, language: UiLanguage) {
  const en = language === 'en';
  switch (code) {
    case 'login_required':
      return en ? 'Sign in to this agent under the server account.' : '请在服务运行账户下登录这个 Agent。';
    case 'command_not_found':
    case 'command_not_executable':
      return en ? 'Check the CLI installation on the server.' : '请检查服务端的命令行程序是否已安装、可执行。';
    case 'protocol_error':
      return en ? 'Agent returned an invalid response. Check the model and CLI version.' : 'Agent 回答格式不兼容，请检查所用模型和程序版本。';
    case 'approval_required':
    case 'interactive_prompt_required':
      return en ? 'This agent requested interactive approval.' : '这个 Agent 要求交互确认，已停止调用。';
    case 'output_too_large':
    case 'resource_limit_exceeded':
      return en ? 'The request or answer is too large. Try a shorter question.' : '请求或回答超出大小限制，请缩短问题或精简上下文。';
    default:
      return undefined;
  }
}
