import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, expect, it, vi } from "vitest";
import App from "../src/App.vue";
import LoginPanel from "../src/components/LoginPanel.vue";
import KnowledgePanel from "../src/components/KnowledgePanel.vue";
import ChatPanel from "../src/components/ChatPanel.vue";
import type { ApiClient } from "../src/api/client";

afterEach(() => vi.unstubAllGlobals());

it("从管理页返回时更新目录，保留仍可访问的知识库和问题草稿", async () => {
  const library = { id: "kb", name: "旧库名", status: "active" };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/health")) return Response.json({ status: "ok" });
    if (url.includes("/knowledge-bases?")) return Response.json([library, { id: "other", name: "其他库", status: "active" }]);
    return Response.json([]);
  }));
  const wrapper = mount(App, {
    global: { stubs: { LoginPanel: true, AdminDirectory: true, OperationsPanel: true, ModelConfigPanel: true } },
  });
  wrapper.getComponent(LoginPanel).vm.$emit("login", "test", { id: "1", username: "admin", is_admin: true });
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
  wrapper.getComponent(LoginPanel).vm.$emit("login", "test", { id: "1", username: "admin", is_admin: true });
  await flushPromises();
  await click("我的会话");
  await wrapper.get('[aria-label="选择会话"]').setValue("c");
  await flushPromises();
  expect(wrapper.text()).toContain("旧库中的答案");
  await wrapper.get("#question").setValue("当前库的问题");
  await wrapper.get(".question-form").trigger("submit");
  await flushPromises();
  await click("管理与运行");
  await click("归档知识库");
  await click("资料与问答");
  expect(wrapper.text()).not.toContain("旧库中的答案");
  expect(wrapper.text()).toContain("来源已不可用");
  expect(stream?.aborted).toBe(false);
  wrapper.unmount();
});

it("再次点击同一引用也重新授权，不复用已删除来源", async () => {
  let reads = 0;
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.includes("/source?")) {
      reads += 1;
      return Promise.resolve(reads === 1 ? new Response("原文") : new Response('{"detail":"来源已删除或不可用"}', { status: 404 }));
    }
    return Promise.resolve(new Response('{"status":"ok"}'));
  }));
  const wrapper = mount(App, { global: { stubs: { LoginPanel: true, KnowledgePanel: true, ChatPanel: true, RetrievalPanel: true } } });
  wrapper.findComponent(LoginPanel).vm.$emit("login", "test-token", { id: "1", username: "admin", is_admin: true });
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

it("首次加载时检查服务并显示真实成功状态", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response('{"status":"ok"}')),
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
    .mockResolvedValueOnce(new Response('{"status":"ok"}'));
  vi.stubGlobal("fetch", fetchMock);
  const wrapper = mount(App);
  await flushPromises();
  expect(wrapper.text()).toContain("暂时无法连接");
  await wrapper.get("button").trigger("click");
  await flushPromises();
  expect(wrapper.text()).toContain("连接正常");
  expect(wrapper.text()).not.toContain("暂时无法连接");
  expect(fetchMock).toHaveBeenCalledTimes(2);
  wrapper.unmount();
});

it("旧账号迟到的401不会清除重新登录的新会话", async () => {
  let finishOld: (response: Response) => void = () => undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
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
  wrapper
    .findComponent(LoginPanel)
    .vm.$emit("login", "first-token", {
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
    .vm.$emit("login", "second-token", {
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
