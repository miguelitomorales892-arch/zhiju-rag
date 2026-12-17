import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, it, vi } from "vitest";
import App from "../src/App.vue";
import LoginPanel from "../src/components/LoginPanel.vue";
import KnowledgePanel from "../src/components/KnowledgePanel.vue";
import ChatPanel from "../src/components/ChatPanel.vue";
import type { ApiClient } from "../src/api/client";

afterEach(() => vi.unstubAllGlobals());

it("跨库检索、带到问答和恢复历史共用范围，同名资料标明来源，缺库时停止发送", async () => {
  const libraries = ["网关", "数据库", "其他"].map(name => ({ id: name, name, status: "active" }));
  const scope = { knowledge_base_ids: ["网关", "数据库"] };
  const saved = { id: "c", title: "排查超时", scope };
  const hits = scope.knowledge_base_ids.map((id, index) => ({
    knowledge_base_id: id, id: "E" + (index + 1), chunk_id: id, filename: "指南.md",
    start_line: 1, end_line: 2, text: "连接超时",
  }));
  const request = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "reader", is_admin: false });
    if (url.includes("/knowledge-bases?")) return Response.json(libraries);
    if (url.endsWith("/conversations")) return Response.json([saved]);
    if (url.includes("/conversations/c?")) return Response.json({ ...saved, turns: [] });
    if (url.endsWith("/retrieval/search") || url.endsWith("/chat/stream")) {
      request(JSON.parse(String(init.body)));
      if (url.endsWith("/retrieval/search")) return Response.json({ results: hits });
      return new Response(
        "event: evidence\ndata: " + JSON.stringify({ citations: hits }) + "\n\n" +
        'event: done\ndata: {"status":"answered","answer":"检查连接[E2]","citation_ids":["E2"]}\n\n'
      );
    }
    return Response.json(url.endsWith("/health") ? { status: "ok" } : []);
  }));
  const wrapper = mount(App);
  await flushPromises();
  await wrapper.get('.extra-libraries input[value="数据库"]').setValue(true);
  await wrapper.get(".workspace-nav button:nth-child(2)").trigger("click");
  await wrapper.get('[aria-label="检索问题"]').setValue("连接超时");
  await wrapper.get(".search-form").trigger("submit");
  await flushPromises();
  expect(request).toHaveBeenLastCalledWith(expect.objectContaining({ ...scope, query: "连接超时" }));
  expect(wrapper.findAll(".result-title").map(item => item.text())).toEqual([
    expect.stringContaining("网关 · 指南.md"), expect.stringContaining("数据库 · 指南.md"),
  ]);
  await wrapper.get(".ask-button").trigger("click");
  await wrapper.get(".temporary-toggle").trigger("click");
  await wrapper.get(".question-form").trigger("submit");
  await flushPromises();
  expect(request).toHaveBeenLastCalledWith(expect.objectContaining({ ...scope, question: "连接超时" }));
  expect(wrapper.get(".source-chips").text()).toContain("数据库 · 指南.md");
  await wrapper.get("#knowledge-scope").setValue("其他");
  expect(wrapper.find(".retrieval-results").exists()).toBe(false);
  await wrapper.get(".history-title").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("当前范围：网关、数据库");
  await wrapper.get("#question").setValue("为什么？");
  await wrapper.get(".question-form").trigger("submit");
  await flushPromises();
  expect(request).toHaveBeenLastCalledWith(expect.objectContaining({ ...scope, conversation_id: "c" }));
  libraries[1].status = "archived";
  await wrapper.get(".scope-heading button").trigger("click");
  await flushPromises();
  expect(wrapper.get("#question").attributes("disabled")).toBeDefined();
  expect(wrapper.get("#knowledge-scope").element).toHaveProperty("value", "");
  wrapper.unmount();
});

it("检索和问答共享筛选，带回检索词前确认替换草稿，保留检索结果且不自动发送", async () => {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "reader", is_admin: false });
    if (url.endsWith("/health")) return Response.json({ status: "ok" });
    if (url.includes("/knowledge-bases?")) return Response.json([{ id: "kb", name: "项目文档", status: "active" }]);
    if (url.endsWith("/retrieval/search")) return Response.json({ results: [] });
    return Response.json([]);
  });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("confirm", vi.fn().mockReturnValueOnce(false).mockReturnValueOnce(true));
  const wrapper = mount(App, { global: { stubs: { LoginPanel: true } } });
  await flushPromises();
  const tabs = wrapper.findAll(".workspace-nav button");
  expect(tabs.map(tab => tab.text())).toEqual(["知识问答", "资料检索", "文档管理"]);
  const input = wrapper.get<HTMLTextAreaElement>("#question");
  await input.setValue("怎么部署？");
  await tabs[2].trigger("click");
  await tabs[0].trigger("click");
  expect(input.element.value).toBe("怎么部署？");
  await wrapper.get(".filter-link").trigger("click");
  await flushPromises();
  expect(wrapper.get<HTMLDetailsElement>(".filter-bar details").element.open).toBe(true);
  await wrapper.get('[aria-label="项目标签筛选"]').setValue("网关");
  await wrapper.get('[aria-label="检索问题"]').setValue("请求超时");
  await wrapper.get(".search-form").trigger("submit");
  await flushPromises();
  await wrapper.get(".ask-button").trigger("click");
  expect(tabs[1].attributes("aria-pressed")).toBe("true");
  expect(input.element.value).toBe("怎么部署？");
  await wrapper.get(".ask-button").trigger("click");
  expect(tabs[0].attributes("aria-pressed")).toBe("true");
  expect(input.element.value).toBe("请求超时");
  expect(wrapper.get(".filter-link").text()).toContain("检索筛选 · 1");
  await tabs[1].trigger("click");
  expect(wrapper.get(".retrieval-results").text()).toContain("找到 0 个片段");
  expect(fetchMock.mock.calls.some(([url]) => url.endsWith("/chat/stream"))).toBe(false);
  wrapper.unmount();
});

it("从管理页返回时更新目录，保留仍可访问的知识库和问题草稿", async () => {
  const library = { id: "kb", name: "旧库名", status: "active" };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "admin", is_admin: true });
    if (url.endsWith("/health")) return Response.json({ status: "ok" });
    if (url.includes("/knowledge-bases?")) return Response.json([library, { id: "other", name: "其他库", status: "active" }]);
    return Response.json([]);
  }));
  const wrapper = mount(App, {
    global: { stubs: { LoginPanel: true, AdminDirectory: true, OperationsPanel: true, ModelConfigPanel: true } },
  });
  await flushPromises();
  await wrapper.get("#question").setValue("保留这条草稿");
  await wrapper.get("nav button:last-child").trigger("click");
  library.name = "新库名";
  await wrapper.get("nav button:first-child").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("当前范围：新库名");
  expect((wrapper.get("#question").element as HTMLTextAreaElement).value).toBe("保留这条草稿");
  await wrapper.get("nav button:last-child").trigger("click");
  library.status = "archived";
  await wrapper.get("nav button:first-child").trigger("click");
  await flushPromises();
  expect((wrapper.get("#knowledge-scope").element as HTMLSelectElement).value).toBe("");
  expect(wrapper.get("#question").attributes("disabled")).toBeDefined();
  wrapper.unmount();
});

it("归档其他知识库后隐藏失效历史，不取消当前库正在生成的回答", async () => {
  const oldLibrary = { id: "old", name: "旧库", status: "active" };
  const conversation = { id: "c", title: "跨库会话", scope: { knowledge_base_ids: ["current"] } };
  let stream: AbortSignal | undefined;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "admin", is_admin: true });
    if (url.endsWith("/health")) return Response.json({ status: "ok" });
    if (url.includes("/knowledge-bases?")) return Response.json([oldLibrary, { id: "current", name: "当前库", status: "active" }]);
    if (url.endsWith("/knowledge-bases/old") && init.method === "PATCH") {
      oldLibrary.status = JSON.parse(String(init.body)).status;
      return Response.json(oldLibrary);
    }
    if (url.endsWith("/conversations")) return Response.json([conversation]);
    if (url.includes("/conversations/c?")) {
      const hidden = oldLibrary.status === "archived";
      return Response.json({ ...conversation, turns: [{
        id: "past", question: "先前的问题", scope: { knowledge_base_ids: ["old"] }, citations: [],
        answer: hidden ? "" : "旧库中的答案", status: hidden ? "source_unavailable" : "answered",
      }] });
    }
    if (url.endsWith("/chat/stream")) {
      stream = init.signal!;
      return new Response(new ReadableStream({ start(controller) {
        init.signal!.addEventListener("abort", () => controller.close());
      } }));
    }
    return Response.json([]);
  }));
  const wrapper = mount(App, { global: { stubs: { LoginPanel: true, OperationsPanel: true, ModelConfigPanel: true } } });
  const click = async (label: string) => {
    await wrapper.findAll("button").find(button => button.text() === label)!.trigger("click");
    await flushPromises();
  };
  await flushPromises();
  await click("跨库会话");
  expect(wrapper.text()).toContain("旧库中的答案");
  await wrapper.get("#question").setValue("当前库的问题");
  await wrapper.get(".question-form").trigger("submit");
  await flushPromises();
  await click("管理与运行");
  await click("归档知识库");
  await click("知识问答");
  expect(wrapper.text()).not.toContain("旧库中的答案");
  expect(wrapper.text()).toContain("来源已不可用");
  expect(stream?.aborted).toBe(false);
  wrapper.unmount();
});

it("再次点击同一引用也重新授权，不复用已删除来源", async () => {
  let reads = 0;
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "admin", is_admin: true });
    if (url.includes("/source?")) {
      reads += 1;
      return Promise.resolve(reads === 1 ? new Response("原文") : new Response('{"detail":"来源已删除或不可用"}', { status: 404 }));
    }
    return Promise.resolve(new Response('{"status":"ok"}'));
  }));
  const wrapper = mount(App, { global: { stubs: { LoginPanel: true, KnowledgePanel: true, ChatPanel: true, RetrievalPanel: true } } });
  await flushPromises();
  const citation = { id: "E1", document_id: "doc", generation_id: "old", upload_id: "u", filename: "guide.md", text: "原文", start_line: 1, end_line: 1, title_path: [], product_version: null };
  wrapper.findComponent(ChatPanel).vm.$emit("source", citation);
  await flushPromises();
  expect(wrapper.find(".source-lines").exists()).toBe(true);
  wrapper.findComponent(ChatPanel).vm.$emit("source", citation);
  await flushPromises();
  expect(reads).toBe(2);
  expect(wrapper.find(".source-lines").exists()).toBe(false);
  wrapper.unmount();
});

it("窄屏可往返原文，临时读取失败保留回答，权限失效则清除", async () => {
  const citation = { id: "E1", document_id: "doc", generation_id: "g", upload_id: "u", filename: "guide.md", text: "片段", start_line: 1, end_line: 1, title_path: [], product_version: null };
  const readSource = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "数据库暂不可用" }, { status: 503 }))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockResolvedValueOnce(new Response("已授权的原文"))
    .mockResolvedValueOnce(Response.json({ detail: "禁止访问" }, { status: 403 }));
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/auth/me")) return Response.json({ id: "1", username: "member", is_admin: false });
    if (url.includes("/source?")) return readSource();
    if (url.endsWith("/conversations")) return Response.json([]);
    if (url.endsWith("/chat/stream")) return new Response(
      'event: evidence\ndata: ' + JSON.stringify({ citations: [citation] }) + '\n\n' +
      'event: done\ndata: {"status":"answered","answer":"已完成的回答[E1]","citation_ids":["E1"]}\n\n'
    );
    return Response.json({ status: "ok" });
  }));
  const wrapper = mount(App, { attachTo: document.body, global: { stubs: { LoginPanel: true, KnowledgePanel: true, RetrievalPanel: true } } });
  await flushPromises();
  wrapper.getComponent(KnowledgePanel).vm.$emit("select", { ids: ["kb"], names: { kb: "资料库" } });
  await flushPromises();
  await wrapper.get(".temporary-toggle").trigger("click");
  await wrapper.get("#question").setValue("如何配置？");
  await wrapper.get(".question-form").trigger("submit");
  await flushPromises();
  const link = wrapper.get<HTMLButtonElement>('[data-citation="E1"]');
  const panel = wrapper.get<HTMLElement>(".source-panel");
  link.element.scrollIntoView = vi.fn();
  panel.element.scrollIntoView = vi.fn();
  link.element.focus();
  await link.trigger("click");
  await flushPromises();
  expect(wrapper.get(".answer-body").text()).toContain("已完成的回答");
  expect(panel.text()).toContain("数据库暂不可用");
  expect(panel.element.scrollIntoView).toHaveBeenCalledOnce();
  expect(document.activeElement).toBe(panel.element);
  await panel.get(".error button").trigger("click");
  await flushPromises();
  expect(panel.text()).toContain("无法连接服务");
  await panel.get(".error button").trigger("click");
  await flushPromises();
  expect(panel.text()).toContain("已授权的原文");
  expect(panel.find(".error").exists()).toBe(false);
  await panel.get(".source-return").trigger("click");
  expect(document.activeElement).toBe(link.element);
  expect(link.element.scrollIntoView).toHaveBeenCalledOnce();
  await link.trigger("click");
  await flushPromises();
  expect(wrapper.text()).not.toContain("已完成的回答");
  expect(wrapper.text()).not.toContain("已授权的原文");
  expect(wrapper.text()).toContain("来源已更新或不可用");
  expect(readSource).toHaveBeenCalledTimes(4);
  wrapper.unmount();
});

it("首次加载时检查服务并显示真实成功状态", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => url.endsWith("/health") ? Response.json({ status: "ok" }) : new Response(null, { status: 401 })),
  );
  const wrapper = mount(App);
  expect(wrapper.text()).toContain("正在检查");
  expect(wrapper.get("button").attributes("disabled")).toBeDefined();
  await flushPromises();
  expect(wrapper.text()).toContain("连接正常");
  expect(wrapper.get("button").attributes("disabled")).toBeUndefined();
  wrapper.unmount();
});

it("失败时提供重试，恢复后清除错误", async () => {
  const fetchMock = vi
    .fn()
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(new Response('{"status":"ok"}'));
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("暂时无法连接");
  await wrapper.get("button").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("连接正常");
  expect(wrapper.text()).not.toContain("暂时无法连接");
  expect(fetchMock).toHaveBeenCalledTimes(3);
  wrapper.unmount();
});

it("旧账号迟到的401不会清除重新登录的新会话", async () => {
  let finishOld: (response: Response) => void = () => undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (url.endsWith("/auth/me")) return Promise.resolve(new Response(null, { status: 401 }));
      if (url.endsWith("/pending"))
        return new Promise<Response>((resolve) => {
          finishOld = resolve;
        });
      if (url.endsWith("/auth/logout"))
        return Promise.resolve(new Response(null, { status: 204 }));
      return Promise.resolve(new Response('{"status":"ok"}'));
    }),
  );
  const wrapper = mount(App, {
    global: {
      stubs: {
        LoginPanel: true,
        KnowledgePanel: true,
        ChatPanel: true,
        SourcePanel: true,
      },
    },
  });
  await flushPromises();
  wrapper
    .findComponent(LoginPanel)
    .vm.$emit("login", {
      id: "1",
      username: "first",
      is_admin: true,
    });
  await flushPromises();
  const oldClient = wrapper
    .findComponent(KnowledgePanel)
    .props("client") as ApiClient;
  const pending = oldClient.open("/pending").catch(() => undefined);
  await wrapper
    .findAll("button")
    .find((button) => button.text() === "退出")!
    .trigger("click");
  await flushPromises();
  wrapper
    .findComponent(LoginPanel)
    .vm.$emit("login", {
      id: "2",
      username: "second",
      is_admin: false,
    });
  await flushPromises();
  finishOld(new Response("{}", { status: 401 }));
  await pending;
  await flushPromises();
  expect(wrapper.text()).toContain("second · 成员");
  expect(wrapper.findComponent(KnowledgePanel).exists()).toBe(true);
  wrapper.unmount();
});
