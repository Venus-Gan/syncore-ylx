import alibabaCloud from '../../assets/provider-icons/model-provider-alibaba-cloud.png';
import deepseek from '../../assets/provider-icons/model-provider-deepseek.png';
import minimax from '../../assets/provider-icons/model-provider-minimax.png';
import kimi from '../../assets/provider-icons/model-provider-moonshot-kimi.png';
import siliconflow from '../../assets/provider-icons/model-provider-siliconflow.png';
import volcengine from '../../assets/provider-icons/model-provider-volcengine.png';
import zhipu from '../../assets/provider-icons/model-provider-zai.png';

const icons: Record<string, string> = {
  deepseek,
  minimax,
  kimi,
  'alibaba-cloud': alibabaCloud,
  zhipu,
  volcengine,
  siliconflow,
};

const aliases: Array<[RegExp, string]> = [
  [/deepseek/i, 'deepseek'],
  [/minimax/i, 'minimax'],
  [/kimi|moonshot/i, 'kimi'],
  [/alibaba|bailian|qwen|通义|百炼/i, 'alibaba-cloud'],
  [/zhipu|bigmodel|glm|智谱/i, 'zhipu'],
  [/volcengine|ark|火山|方舟/i, 'volcengine'],
  [/siliconflow|硅基/i, 'siliconflow'],
];

export function providerIcon(icon: string | null | undefined): string | null {
  return (icon && icons[icon]) || null;
}

/** Provider 行没有独立 icon 字段时，用稳定 ID/名称推断；失败回退首字母。 */
export function providerIconFor(provider: {id?: string; name?: string}): string | null {
  const text = [provider.id, provider.name].filter(Boolean).join(' ');
  for (const [pattern, key] of aliases) {
    if (pattern.test(text)) return icons[key] ?? null;
  }
  return null;
}
