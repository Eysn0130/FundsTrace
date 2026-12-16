import {createRequire} from 'node:module';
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

// Node's fetch has independent, five-minute HTTP header and body deadlines. Keep the
// Host's existing dispatcher (including its proxy policy) for every route.
export function localRequestTimeout(origin, timeoutMs) {
  return dispatch => (options, handler) => {
    if (options.origin === origin && options.path === '/v1/chat/completions' && options.method === 'POST')
      options = {...options, headersTimeout:timeoutMs, bodyTimeout:timeoutMs};
    return dispatch(options, handler);
  };
}

export function apply(ctx, {model, waiting, httpTimeoutMs}) {
  if (httpTimeoutMs) {
    let installed = false;
    ctx.on('llm-pi-ai/request-headers', (request, _headers, next) => {
      if (!installed && model && request.provider === localProvider && request.model === model
          && /^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/v1$/.test(request.baseURL)) {
        const {getGlobalDispatcher, setGlobalDispatcher} = createRequire(process.argv[1])('undici');
        const prior = getGlobalDispatcher();
        const scoped = prior.compose(localRequestTimeout(new URL(request.baseURL).origin, httpTimeoutMs));
        ctx.effect(() => {
          setGlobalDispatcher(scoped);
          return () => { if (getGlobalDispatcher() === scoped) setGlobalDispatcher(prior); };
        });
        installed = true;
      }
      return next();
    });
  }
  let implicit = false;
  // A recorded selection takes precedence over the profile default. Append the next choice
  // through Harness so prior requests and messages still name the model that produced them.
  function select(agent) {
    if (!model || waiting && (agent.status !== 'idle' || agent.session.header.origin)) return;
    const selected = agent.model.current();
    if (replacesLocalModel(selected, model)) agent.model.select({...selected, model});
    // The pinned bundle's fallback is not an explicit choice. Never replace
    // a recorded request, a pending selection, or a user's saved default.
    else if (implicit && selected?.provider === 'deepseek-official' && selected.model === 'deepseek-flash'
        && !selected.reasoningEffort && ctx.get('sessionProjections').snapshot(agent.session, ['modelSelection'])
          .values.modelSelection?.next === null) agent.model.select({provider:localProvider, model});
  }
  ctx.on('agent/created', ({agent}) => select(agent));
  if (waiting) {
    const receive = message => {
      if (model || message?.type !== 'fundstrace-local-ready') return;
      const {route, key} = message;
      if (route?.provider !== localProvider || route.models?.length !== 1 || route.models[0]?.id !== 'qwen35-9b'
          || route.api !== 'openai-completions' || !/^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/v1$/.test(route.baseURL)
          || typeof key !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(key)) return;
      try {
        if (ctx.get('llm').listProviders().some(p => p.id === localProvider)) return;
        // Launch-time environment references are immutable. Keep the late key
        // out of configuration and authorize only this exact local route.
        const detach = ctx.on('llm-pi-ai/request-headers', (request, headers, next) => {
          const outgoing = next();
          if (request.provider === localProvider && request.model === model && request.baseURL === route.baseURL)
            outgoing.set('Authorization', 'Bearer ' + key);
          return outgoing;
        }, {prepend:true});
        const {displayName, api, baseURL, models, retryPolicy, streamIdleTimeoutMs, timeoutMs, headers} = route;
        try { ctx.get('piAiProviders').register(localProvider, {displayName, api, baseURL, models, retryPolicy, streamIdleTimeoutMs, timeoutMs, headers}); }
        catch (error) { detach(); throw error; }
        model = models[0].id;
        implicit = message.implicit === true;
        // A later profile choice must not be treated as the startup fallback.
        ctx.on('app-boot/config-reload', () => { implicit = false; });
        ctx.on('agent/status', ({agent, status}) => { if (status === 'idle') select(agent); });
        for (const agent of ctx.get('agents').list()) select(agent);
      } catch { ctx.logger.warn('The local model could not be activated for this case.'); }
    };
    ctx.effect(() => {
      process.on('message', receive);
      return () => { process.off('message', receive); };
    });
  }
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
