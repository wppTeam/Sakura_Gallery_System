<template>
  <section class="not-found" aria-labelledby="notfound-title">
    <div class="nf-petals" aria-hidden="true">
      <span class="nf-petal nf-petal--1" />
      <span class="nf-petal nf-petal--2" />
      <span class="nf-petal nf-petal--3" />
    </div>

    <div class="nf-card">
      <p class="nf-eyebrow">404 · PAGE NOT FOUND</p>
      <p class="nf-code" aria-hidden="true">404</p>
      <h1 id="notfound-title" class="nf-title">这一页躲进樱花雨里了</h1>
      <p class="nf-desc">
        你访问的地址不存在、已移动，或者被风吹走了。不妨回到首页，或去探索页看看校园里的光与四季。
      </p>
      <div class="nf-actions">
        <RouterLink class="btn btn--primary nf-btn" to="/">返回首页</RouterLink>
        <RouterLink class="btn btn--ghost nf-btn" to="/explore">去探索页看看</RouterLink>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
// 404 页已挂载在 PublicLayout 子路由中，自带顶栏、页脚与唯一 <main id="main">
</script>

<style scoped>
.not-found {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: min(68vh, 620px);
  padding: clamp(40px, 7vw, 88px) var(--margin, 24px);
  overflow: hidden;
  background:
    radial-gradient(50em 24em at 12% 0%, rgba(232, 98, 140, 0.1) 0%, transparent 62%),
    radial-gradient(42em 22em at 92% 100%, rgba(214, 232, 247, 0.55) 0%, transparent 60%);
}

.nf-petals {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.nf-petal {
  position: absolute;
  width: 84px;
  height: 84px;
  border-radius: 62% 38% 58% 42% / 48% 56% 44% 52%;
  background: linear-gradient(140deg, rgba(232, 98, 140, 0.2), rgba(232, 98, 140, 0.04));
  transform: rotate(24deg);
}

.nf-petal--1 {
  top: 12%;
  left: 10%;
}

.nf-petal--2 {
  top: 22%;
  right: 12%;
  width: 110px;
  height: 110px;
  transform: rotate(-20deg);
}

.nf-petal--3 {
  bottom: 10%;
  left: 22%;
  width: 64px;
  height: 64px;
  transform: rotate(48deg);
}

.nf-card {
  position: relative;
  z-index: 1;
  width: min(560px, 100%);
  padding: clamp(28px, 5vw, 48px) clamp(22px, 5vw, 48px);
  border-radius: var(--r-card, 20px);
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  box-shadow: var(--shadow-lift, 0 12px 32px rgba(201, 58, 99, 0.16));
  text-align: center;
}

.nf-eyebrow {
  margin: 0;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: var(--sakura-deep, #c93a63);
}

.nf-code {
  margin: 10px 0 0;
  font-family: var(--display, 'ZCOOL QingKe HuangYou', sans-serif);
  font-size: clamp(92px, 18vw, 148px);
  line-height: 0.95;
  color: var(--sakura, #e8628c);
  letter-spacing: 0.04em;
}

.nf-title {
  margin: 8px 0 0;
  font-family: var(--font, 'Noto Sans SC', sans-serif);
  font-size: clamp(24px, 3.4vw, 32px);
  font-weight: 700;
  line-height: 1.3;
  color: var(--ink, #4a2b35);
}

.nf-desc {
  margin: 12px auto 0;
  max-width: 30em;
  font-size: 14px;
  line-height: 1.85;
  color: var(--muted, #63474f);
}

.nf-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 12px;
  margin-top: 24px;
}

.nf-btn {
  min-height: 44px;
  padding: 0 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

@media (prefers-reduced-motion: no-preference) {
  .nf-petal--1 {
    animation: nf-drift 9s ease-in-out infinite;
  }

  .nf-petal--2 {
    animation: nf-drift 11s ease-in-out infinite reverse;
  }

  .nf-petal--3 {
    animation: nf-drift 8s ease-in-out infinite;
  }
}

@keyframes nf-drift {
  0%,
  100% {
    translate: 0 0;
  }
  50% {
    translate: 0 10px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .nf-petal {
    animation: none;
  }
}
</style>
