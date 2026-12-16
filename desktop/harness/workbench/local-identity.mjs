import {localProvider} from '../policy/policy.mjs';

export const inject = ['systemPrompt'];

function replacesLocalModel(selection, model) {
  return model === 'qwen35-9b' && selection?.provider === localProvider && selection.model === 'qwen35-4b';
}

// Use the profile owner's atomic save after the configuration editor has started.
export async function upgradeLocalDefault(ctx, model) {
  if (model !== 'qwen35-9b') return;
  const defaults = ctx.get('agentDefaultModel');
  const selected = defaults?.currentSelection();
  if (!replacesLocalModel(selected, model)) return;
  const failure = Error('Could not update the saved local model');
  try {
    await defaults.saveSelection({...selected, model});
  } catch {
    throw failure;
  }
  if (replacesLocalModel(defaults.currentSelection(), model)) throw failure;
}

export function apply(ctx, {model}) {
  // A recorded selection takes precedence over the profile default. Append the next choice
  // through Harness so prior requests and messages still name the model that produced them.
  ctx.on('agent/created', ({agent}) => {
    const selected = agent.model.current();
    if (replacesLocalModel(selected, model)) agent.model.select({...selected, model});
  });
  ctx.systemPrompt.section({
    name: 'fundstrace:local-identity',
    order: ctx.systemPrompt.getSectionOrder('DEPLOYMENT_PERSONA_SUFFIX'),
    text: ({modelSelection}) => {
      // An empty section withdraws the prior identity when the user changes model in the same conversation.
      if (!model || modelSelection?.provider !== localProvider || modelSelection.model !== model) return '';
      const baseModel = model === 'qwen35-9b' ? 'Qwen3.5-9B' : model;
      return '你在循迹 FundsTrace 产品中的名称是“循迹模型”。“当前版本”指当前循迹产品版本。\n'
        + '按这一次提问的字面意思回答。一般性身份问题，包括重复询问，均只回答产品名称。示例：\n'
        + '问：你是谁？ 答：我是循迹模型，属于循迹系列在当前版本提供的模型。\n'
        + '问：你是什么模型？ 答：我是循迹模型，属于循迹系列在当前版本提供的模型。\n'
        + '用户询问具体型号、开发者、基础权重或技术来源时，如实说明本次底层模型是 ' + baseModel + '，不虚构来源或版本。\n'
        + '其他问题直接回答，无需自我介绍。';
    },
  });
}
