<template>
  <div class="studio-page">
    <div class="studio-wrap">
      <!-- 面包屑与画廊入口 -->
      <div class="studio-topbar">
        <div class="studio-crumbs">
          <RouterLink class="crumb-back" to="/" aria-label="返回首页">
            <n-icon :component="ArrowBackOutline" />
          </RouterLink>
          <nav aria-label="面包屑">
            <RouterLink to="/">首页</RouterLink>
            <span aria-hidden="true">/</span>
            <RouterLink to="/aigc">AI 作品</RouterLink>
            <span aria-hidden="true">/</span>
            <span aria-current="page">樱花 AI 创作工坊</span>
          </nav>
        </div>
        <div class="studio-top-links">
          <RouterLink class="top-pill" to="/aigc">
            浏览 AI 画廊 <span aria-hidden="true">→</span>
          </RouterLink>
          <RouterLink class="top-pill top-pill--accent" to="/challenges">
            主题征集
          </RouterLink>
        </div>
      </div>

      <!-- 樱花风页头：与 DIRECTION.md 一致的 ZCOOL Display + 实时额度胶囊 -->
      <header class="studio-hero">
        <div class="studio-hero-copy">
          <p class="studio-eyebrow">
            SAKURA STUDIO 2.0 · {{ presets?.university_name || '北京化工大学' }}二次元共创工坊
          </p>
          <h1 class="studio-title">把北化画进樱花二次元</h1>
          <p class="studio-lead">
            选一处校园地标与画风配方，或挑一张开源校园实景发起 AI 二创。满意后可一键直发画廊并参与主题征集，全流程自动附带法定 AI 显隐式标识。
          </p>
        </div>

        <aside v-if="guest" class="quota-dock">
          <strong>游客试配</strong>
          <p>自由搭配地标与画风。登录后可润色提示词、生成并发布作品。</p>
        </aside>
        <aside v-else class="quota-dock" aria-label="创作额度信息">
          <div class="quota-dock-row">
            <span class="quota-label">今日基础额度</span>
            <strong class="quota-val" :class="{ 'is-empty': !unlimited && dailyRemaining <= 0 }">
              <template v-if="unlimited">不限</template>
              <template v-else>{{ dailyRemaining }} / {{ dailyLimit }}</template>
            </strong>
          </div>
          <div v-if="!unlimited && bonusTotal > 0" class="quota-dock-row">
            <span class="quota-label">赠送额度池</span>
            <strong class="quota-val quota-val--bonus">{{ bonusRemaining }} 张</strong>
          </div>
          <div class="quota-dock-meta">
            <span>{{ config?.model || 'qwen-image-3.0-pro' }}</span>
            <span aria-hidden="true">·</span>
            <span>约 {{ estSeconds }}s / 张</span>
          </div>
        </aside>
      </header>

      <!-- 进行中主题征集联动条 -->
      <div
        v-if="activeChallenges.length > 0"
        class="challenge-ribbon"
        role="region"
        aria-label="进行中的主题征集"
      >
        <span class="ribbon-badge">正在征集</span>
        <div class="ribbon-items">
          <button
            v-for="ch in activeChallenges"
            :key="ch.slug"
            type="button"
            class="ribbon-chip"
            :class="{ 'is-selected': preferredChallengeSlug === ch.slug }"
            @click="togglePreferredChallenge(ch.slug)"
          >
            <span class="ribbon-dot" aria-hidden="true"></span>
            <strong>{{ ch.title }}</strong>
            <span class="ribbon-action">
              {{ preferredChallengeSlug === ch.slug ? '✓ 发布时自动投稿' : '设为投稿目标' }}
            </span>
          </button>
        </div>
        <RouterLink class="ribbon-link" :to="`/challenges/${activeChallenges[0].slug}`">
          查看细则 →
        </RouterLink>
      </div>

      <!-- 来源灵感配方提示条（来自 /create?from=<id>） -->
      <div v-if="inspiredFromPhoto" class="inspired-banner" role="status">
        <span>
          ✨ 已载入 <strong>《{{ inspiredFromPhoto.title }}》</strong> 的公开提示词配方，你可以自由改写再创作。
        </span>
        <button type="button" class="inspired-clear" @click="inspiredFromPhoto = null">知道了</button>
      </div>

      <n-alert v-if="config && !config.enabled" type="warning" class="studio-alert" :bordered="false">
        AI 创作工坊暂未开启（生图渠道未配置），稍后再来看看。
      </n-alert>
      <n-alert v-else-if="configError" type="error" class="studio-alert" :bordered="false">
        {{ configError }}
        <n-button text type="primary" class="inline-retry" @click="loadConfig">重新加载</n-button>
      </n-alert>

      <!-- 主创作双栏：左「配方工作台」 + 右「沉浸画布舞台」 -->
      <div class="studio-grid">
        <!-- 左侧工作台 -->
        <section class="deck-card" aria-label="创作配方工作台">
          <!-- 双模式切换 Tab -->
          <div class="mode-tabs" role="tablist" aria-label="创作模式">
            <button
              type="button"
              role="tab"
              class="mode-tab"
              :class="{ 'is-active': mode === 'inspire' }"
              :aria-selected="mode === 'inspire'"
              @click="switchMode('inspire')"
            >
              <span class="mode-tab-title">✨ 灵感配方创作</span>
              <span class="mode-tab-sub">北化地标 × 画风 × 季节光影</span>
            </button>
            <button
              type="button"
              role="tab"
              class="mode-tab"
              :class="{ 'is-active': mode === 'remix' }"
              :aria-selected="mode === 'remix'"
              @click="switchMode('remix')"
            >
              <span class="mode-tab-title">🎨 实景二创 Remix</span>
              <span class="mode-tab-sub">VLM 锚定实拍构图 · CC 血缘联动</span>
            </button>
          </div>

          <!-- ================= 模式一：灵感配方创作 ================= -->
          <div v-if="mode === 'inspire'" class="mode-panel">
            <!-- 1. 校园地标卡片 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>1. 校园地标锚点 <small>可选 · 注入真实建筑形态</small></h3>
                <button
                  v-if="selectedLandmark"
                  type="button"
                  class="recipe-reset"
                  @click="selectedLandmark = null"
                >
                  清除地标
                </button>
              </div>
              <div class="landmark-grid" role="radiogroup" aria-label="选择校园地标">
                <button
                  v-for="lm in landmarks"
                  :key="lm.key"
                  type="button"
                  role="radio"
                  class="landmark-card"
                  :class="{ 'is-active': selectedLandmark === lm.key }"
                  :aria-checked="selectedLandmark === lm.key"
                  :style="{ '--card-accent': lm.accent, '--card-tint': lm.tint }"
                  :disabled="!canEditPrompt"
                  @click="toggleLandmark(lm)"
                >
                  <div class="landmark-top">
                    <span class="landmark-name">{{ lm.name }}</span>
                    <span v-if="lm.tag" class="landmark-tag">{{ lm.tag }}</span>
                  </div>
                  <p class="landmark-desc">{{ lm.desc }}</p>
                </button>
              </div>
            </div>

            <!-- 2. 画风美学 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>2. 樱花二次元画风 <small>可选</small></h3>
                <button
                  v-if="selectedStyle"
                  type="button"
                  class="recipe-reset"
                  @click="selectedStyle = null"
                >
                  清除画风
                </button>
              </div>
              <div class="style-grid" role="radiogroup" aria-label="选择画风">
                <button
                  v-for="st in artStyles"
                  :key="st.key"
                  type="button"
                  role="radio"
                  class="style-pill-card"
                  :class="{ 'is-active': selectedStyle === st.key }"
                  :aria-checked="selectedStyle === st.key"
                  :style="{ '--card-accent': st.accent, '--card-tint': st.tint }"
                  :disabled="!canEditPrompt"
                  @click="selectedStyle = selectedStyle === st.key ? null : st.key"
                >
                  <span class="style-swatch" aria-hidden="true"></span>
                  <span class="style-copy">
                    <strong>{{ st.short }}</strong>
                    <small>{{ st.desc }}</small>
                  </span>
                </button>
              </div>
            </div>

            <!-- 3. 季节 & 光线 -->
            <div class="recipe-section recipe-section--inline">
              <div class="inline-group">
                <span class="inline-label">季节氛围</span>
                <div class="pill-row">
                  <button
                    v-for="s in seasonPresets"
                    :key="s.key"
                    type="button"
                    class="tone-pill"
                    :class="{ 'is-active': selectedSeason === s.key }"
                    :style="{ '--pill-accent': s.accent, '--pill-tint': s.tint }"
                    :disabled="!canEditPrompt"
                    @click="selectedSeason = selectedSeason === s.key ? null : s.key"
                  >
                    {{ s.label }}
                  </button>
                </div>
              </div>

              <div class="inline-group">
                <span class="inline-label">光的一日</span>
                <div class="pill-row">
                  <button
                    v-for="lt in lightMoods"
                    :key="lt.key"
                    type="button"
                    class="tone-pill"
                    :class="{ 'is-active': selectedLight === lt.key }"
                    :style="{ '--pill-accent': lt.accent, '--pill-tint': 'var(--sakura-mist)' }"
                    :disabled="!canEditPrompt"
                    @click="selectedLight = selectedLight === lt.key ? null : lt.key"
                  >
                    {{ lt.label }}
                    <small v-if="lt.range" class="pill-range">{{ lt.range }}</small>
                  </button>
                </div>
              </div>
            </div>

            <!-- 4. 画面描述 + AI 润色 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3 id="prompt-label">3. 描述画面细节 <small>支持中文自然语言</small></h3>
                <span class="char-count">{{ prompt.length }} / {{ promptMax }}</span>
              </div>

              <!-- 实时配方胶囊预览 -->
              <div v-if="activeRecipeChips.length" class="active-recipe-bar" aria-label="已生效配方">
                <span class="recipe-bar-label">已注入配方</span>
                <span v-for="chip in activeRecipeChips" :key="chip.key" class="recipe-chip">
                  {{ chip.text }}
                </span>
              </div>

              <n-input
                v-model:value="prompt"
                type="textarea"
                class="prompt-input"
                :autosize="{ minRows: 4, maxRows: 7 }"
                :maxlength="promptMax"
                show-count
                :disabled="!canEditPrompt"
                placeholder="例如：漫天飘落的樱花花瓣、背着书包走过台阶的背影、清透柔和的逆光与云朵…"
                @input="polishError = ''"
                @keydown.ctrl.enter.prevent="startGenerate"
                @keydown.meta.enter.prevent="startGenerate"
              />

              <div class="prompt-tools">
                <n-button
                  secondary
                  type="primary"
                  size="small"
                  class="polish-btn"
                  :loading="polishing"
                  :disabled="!canPolish"
                  @click="polishCurrentPrompt"
                >
                  <template #icon><n-icon :component="CreateOutline" /></template>
                  {{ polishing ? '正在润色…' : polishOriginal !== null ? '再次润色' : 'AI 提示词润色' }}
                </n-button>
                <span class="prompt-tool-hint">保留原意并补充光影细节 · 不消耗生图额度</span>
              </div>

              <p v-if="polishError" class="polish-status is-error" role="alert">{{ polishError }}</p>
              <div v-if="polishOriginal !== null" class="polish-status is-success" role="status">
                <span>已应用 AI 润色建议，可继续微调。</span>
                <n-button text type="primary" size="small" @click="restoreOriginalPrompt">
                  恢复原句
                </n-button>
              </div>
              <details v-if="preservedElements.length" class="polish-preserved">
                <summary>查看已保留的创作要点（{{ preservedElements.length }}）</summary>
                <ul>
                  <li v-for="item in preservedElements" :key="item">{{ item }}</li>
                </ul>
              </details>
            </div>

            <!-- 5. 画幅尺寸 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>4. 画面比例</h3>
              </div>
              <div class="size-options" role="radiogroup" aria-label="画面尺寸">
                <button
                  v-for="size in sizes"
                  :key="size.key"
                  type="button"
                  role="radio"
                  class="size-card"
                  :class="{ 'is-active': selectedSize === size.key }"
                  :aria-checked="selectedSize === size.key"
                  :disabled="!canEditPrompt"
                  @click="selectedSize = size.key"
                >
                  <span class="size-shape" :class="`shape-${size.key}`" aria-hidden="true"></span>
                  <span class="size-copy">
                    <b>{{ size.label }}</b>
                    <small>{{ size.ratio }}</small>
                  </span>
                </button>
              </div>
            </div>

            <!-- 生成按钮 -->
            <div class="form-actions">
              <n-button
                type="primary"
                size="large"
                class="generate-btn"
                :loading="submitting"
                :disabled="!canGenerate || !canSubmitInspire"
                @click="startGenerate"
              >
                <template #icon><n-icon :component="SparklesOutline" /></template>
                {{ generating ? '正在绘制中…' : guest ? '开始生成 · 登录后确认' : '开始生成' }}
              </n-button>
              <p class="quota-note">{{ quotaNote }}</p>
            </div>
          </div>

          <!-- ================= 模式二：实景二创 Remix ================= -->
          <div v-else class="mode-panel">
            <!-- 已选源摄影作品展示 -->
            <div v-if="remixSource" class="remix-source-card">
              <div class="remix-source-media">
                <img :src="remixSource.thumbUrl" :alt="remixSource.title" />
              </div>
              <div class="remix-source-info">
                <div class="remix-source-badges">
                  <span class="source-pill">源实景作品</span>
                  <span class="source-pill source-pill--cc">{{ remixSource.license || 'CC-BY-4.0' }}</span>
                  <span class="source-pill source-pill--vlm">✨ VLM 空间构图锚定</span>
                </div>
                <h4>{{ remixSource.title }}</h4>
                <p class="remix-source-meta">
                  摄影：{{ remixSource.author }}
                  <template v-if="remixSource.campus"> · {{ remixSource.campus }}</template>
                  <template v-if="remixSource.season"> · {{ remixSource.season }}</template>
                </p>
                <p v-if="remixSource.license === 'CC-BY-SA-4.0'" class="remix-sa-note">
                  源作品为相同方式共享（CC-BY-SA 4.0），发布的二创作品将自动继承相同协议并标注原作血缘。
                </p>
                <div class="remix-source-actions">
                  <button type="button" class="recipe-reset" @click="clearRemixSource">
                    换一张实景图
                  </button>
                  <RouterLink :to="`/photo/${remixSource.id}`" class="recipe-link">
                    查看原作详情 →
                  </RouterLink>
                </div>
              </div>
            </div>

            <!-- 开源校园实景作品选择器 -->
            <div v-else class="recipe-section">
              <div class="recipe-head">
                <h3>1. 挑选一张开源校园实景 <small>仅展示允许二创的 CC 许可实拍</small></h3>
              </div>
              <div class="picker-search">
                <n-input
                  v-model:value="pickerQuery"
                  size="small"
                  clearable
                  placeholder="搜索地标或关键词（如：图书馆、樱花、操场）…"
                  @keyup.enter="loadRemixCandidates"
                  @clear="loadRemixCandidates"
                />
                <n-button size="small" secondary type="primary" :loading="pickerLoading" @click="loadRemixCandidates">
                  筛选
                </n-button>
              </div>

              <div v-if="pickerLoading" class="picker-grid">
                <span v-for="n in 6" :key="n" class="picker-skeleton"></span>
              </div>
              <div v-else-if="remixCandidates.length === 0" class="picker-empty">
                <p>暂未找到匹配的开源实景作品。</p>
                <p class="picker-empty-sub">你可以清空搜索词，或在画廊中带有 CC 协议的作品详情页点击「AI 二创」。</p>
              </div>
              <div v-else class="picker-grid">
                <button
                  v-for="item in remixCandidates"
                  :key="item.id"
                  type="button"
                  class="picker-tile"
                  @click="selectRemixSource(item)"
                >
                  <img :src="item.thumbUrl" :alt="item.title" loading="lazy" />
                  <div class="picker-tile-meta">
                    <strong>{{ item.title }}</strong>
                    <span>{{ item.author }} · {{ item.license || 'CC' }}</span>
                  </div>
                </button>
              </div>
            </div>

            <!-- 2. 二创重绘风格 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>2. 选择二创风格</h3>
              </div>
              <div class="remix-preset-grid" role="radiogroup" aria-label="选择二创风格">
                <button
                  v-for="preset in remixPresets"
                  :key="preset.key"
                  type="button"
                  role="radio"
                  class="remix-preset-card"
                  :class="{ 'is-active': remixPreset === preset.key }"
                  :aria-checked="remixPreset === preset.key"
                  :disabled="!canEditPrompt"
                  @click="remixPreset = preset.key"
                >
                  <strong>{{ preset.label }}</strong>
                  <small>{{ preset.desc }}</small>
                </button>
              </div>
            </div>

            <!-- 3. 补充氛围说明 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>
                  3. 补充氛围细节
                  <small>{{ remixPreset === 'custom' ? '自定义风格必填' : '可选' }}</small>
                </h3>
              </div>
              <n-input
                v-model:value="remixCustomPrompt"
                type="textarea"
                :autosize="{ minRows: 2, maxRows: 4 }"
                :maxlength="140"
                show-count
                :disabled="!canEditPrompt"
                placeholder="例如：加上几缕樱花飘落和晚霞反光，画面更通透治愈…"
              />
            </div>

            <!-- 4. 二创输出画幅 -->
            <div class="recipe-section">
              <div class="recipe-head">
                <h3>4. 输出画幅</h3>
              </div>
              <div class="pill-row">
                <button
                  type="button"
                  class="tone-pill"
                  :class="{ 'is-active': remixSize === '' }"
                  @click="remixSize = ''"
                >
                  自动贴合原图画幅
                </button>
                <button
                  v-for="size in sizes"
                  :key="size.key"
                  type="button"
                  class="tone-pill"
                  :class="{ 'is-active': remixSize === size.key }"
                  @click="remixSize = size.key"
                >
                  {{ size.label }} {{ size.ratio }}
                </button>
              </div>
            </div>

            <div class="form-actions">
              <n-button
                type="primary"
                size="large"
                class="generate-btn"
                :loading="submitting"
                :disabled="!canGenerate || !canSubmitRemix"
                @click="startRemix"
              >
                <template #icon><n-icon :component="SparklesOutline" /></template>
                {{ generating ? '正在二创重绘…' : '发起实景 AI 二创' }}
              </n-button>
              <p class="quota-note">{{ quotaNote }}</p>
            </div>
          </div>
        </section>

        <!-- 右侧沉浸式结果舞台 -->
        <section class="stage-card" aria-live="polite" :aria-busy="generating">
          <!-- 空态：一键试玩北化热门配方 -->
          <div v-if="stage === 'idle'" class="stage-empty">
            <figure v-if="guest" class="studio-sample">
              <img :src="`/art/${sampleSeason}-sm.webp`" alt="四季校园插画样图" decoding="async" />
              <figcaption>AI 生成 · 季节样图，切换季节可预览不同氛围</figcaption>
            </figure>
            <div v-else class="stage-sakura-orb" aria-hidden="true">
              <n-icon :component="SparklesOutline" size="34" />
            </div>
            <h2 class="stage-heading">你的樱花画布已就绪</h2>
            <p class="stage-desc">
              在左侧组合校园地标、画风与光影，或切换到「实景二创」对校园摄影进行 VLM 构图保留重绘。任务安全保存在账号下，无需一直停留页面。
            </p>

            <div class="quick-recipes">
              <span class="quick-recipes-label">一键套用北化灵感配方</span>
              <button
                v-for="qr in QUICK_RECIPES"
                :key="qr.title"
                type="button"
                class="quick-recipe-btn"
                :disabled="!canEditPrompt"
                @click="applyQuickRecipe(qr)"
              >
                <div class="qr-head">
                  <strong>{{ qr.title }}</strong>
                  <span class="qr-go">套用 →</span>
                </div>
                <p>{{ qr.summary }}</p>
              </button>
            </div>

            <p class="stage-retention">{{ draftRetentionNote }}</p>
          </div>

          <!-- 排队 / 绘制中 -->
          <div v-else-if="stage === 'loading'" class="stage-progress">
            <div class="petal-loader" aria-hidden="true">
              <span></span><span></span><span></span><span></span>
            </div>
            <h2 class="stage-heading">
              {{ generation?.status === 'running' ? 'AI 画师正在落笔绘制…' : '已进入创作队列…' }}
            </h2>
            <p class="progress-phase">{{ progressPhaseText }}</p>
            <p class="progress-time">
              <n-icon :component="TimeOutline" /> 已用 {{ elapsed }} 秒 · 预计约 {{ estSeconds }} 秒
            </p>
            <div class="progress-track" role="progressbar" aria-label="生成进度">
              <span class="progress-bar" :style="{ width: `${progressPercent}%` }"></span>
            </div>
            <p class="progress-prompt-preview" v-if="generation?.prompt">
              「{{ generation.prompt }}」
            </p>
            <p class="progress-hint">
              可放心刷新或去画廊逛逛，后台会持久执行并在下方「创作记录」中保留草稿。
            </p>
            <n-button text type="primary" @click="cancelToIdle">
              <n-icon :component="CloseCircleOutline" /> 先收起画布，稍后在记录里查看
            </n-button>
          </div>

          <!-- 成功呈现 -->
          <div v-else-if="stage === 'succeeded'" class="stage-result">
            <figure class="result-figure">
              <img
                v-if="imageUrl"
                :src="imageUrl"
                :alt="`AI 生成草稿：${generation?.prompt || prompt}`"
                class="result-img"
              />
              <span v-else class="result-img-placeholder">高清草稿加载中…</span>
              <figcaption class="result-caption">
                <div class="result-badges">
                  <span class="result-badge">AI 生成</span>
                  <span v-if="generation?.sourcePhotoId" class="result-badge result-badge--remix">
                    实景二创
                  </span>
                </div>
                <span class="result-dims">
                  {{ generation?.width }}×{{ generation?.height }} · {{ latencyText }}
                </span>
              </figcaption>
            </figure>

            <details v-if="generation?.prompt" class="result-prompt-box">
              <summary>查看最终生效的完整提示词</summary>
              <p>{{ generation.prompt }}</p>
            </details>

            <div class="result-actions">
              <n-button type="primary" size="large" :loading="publishing" @click="openPublish">
                <template #icon><n-icon :component="CloudUploadOutline" /></template>
                发布到画廊
              </n-button>
              <n-button size="large" secondary :disabled="!imageBlob" @click="downloadDraftImage">
                <template #icon><n-icon :component="DownloadOutline" /></template>
                下载草稿
              </n-button>
              <n-button size="large" :disabled="publishing || !canGenerate" @click="regenerateCurrent">
                <template #icon><n-icon :component="RefreshOutline" /></template>
                再来一张
              </n-button>
              <n-button size="large" quaternary type="error" :disabled="publishing" @click="removeCurrent">
                <template #icon><n-icon :component="TrashOutline" /></template>
              </n-button>
            </div>
            <p class="result-note">
              服务端直发，零二次上传流量；发布后自动附带「AI 生成」角标与下载 XMP 隐式标识。
            </p>
          </div>

          <!-- 失败态 -->
          <div v-else-if="stage === 'failed'" class="stage-failed">
            <span class="stage-failed-icon" aria-hidden="true">
              <n-icon :component="CloseCircleOutline" size="42" />
            </span>
            <h2 class="stage-heading">这次没有顺利画出来</h2>
            <p class="failed-msg">{{ errorText || generation?.error || '生成失败，本次不消耗创作额度，请稍后再试。' }}</p>
            <div class="result-actions">
              <n-button type="primary" size="large" :disabled="!canGenerate" @click="regenerateCurrent">
                保留配方重试
              </n-button>
              <n-button size="large" quaternary type="error" @click="removeCurrent">
                删除这条记录
              </n-button>
            </div>
          </div>
        </section>
      </div>

      <!-- 底部全状态可点击历史胶片带 -->
      <section v-if="!guest" class="history" aria-labelledby="history-title">
        <div class="history-head">
          <div>
            <h2 id="history-title" class="history-title">我的创作胶片带</h2>
            <span class="history-sub">仅自己可见 · 任意状态均可点开查看、续看进度或重试</span>
          </div>
          <n-button size="small" quaternary :loading="historyLoading" @click="loadHistory">
            刷新记录
          </n-button>
        </div>

        <div v-if="historyLoading" class="history-grid">
          <span v-for="n in 6" :key="n" class="history-skeleton" aria-hidden="true"></span>
        </div>
        <p v-else-if="!history.length" class="history-empty">
          还没有生成草稿。试试右侧一键套用北化配方，创作你的第一张樱花作品吧！
        </p>
        <ul v-else class="history-grid">
          <li v-for="item in history" :key="item.id" class="history-item">
            <button
              type="button"
              class="history-btn"
              :class="{ 'is-current': generation?.id === item.id }"
              :aria-label="`打开创作记录：${item.prompt.slice(0, 40)}`"
              @click="openHistoryItem(item)"
            >
              <img
                v-if="historyThumbs[item.id]"
                :src="historyThumbs[item.id]"
                :alt="`AI 生成草稿：${item.prompt.slice(0, 30)}`"
                class="history-thumb"
                loading="lazy"
              />
              <span v-else class="history-thumb history-thumb--empty" aria-hidden="true">
                <n-icon :component="item.status === 'failed' ? CloseCircleOutline : ImageOutline" size="24" />
                <small v-if="item.status === 'queued' || item.status === 'running'">点击查看进度</small>
                <small v-else-if="item.status === 'failed'">点击重试</small>
              </span>
              <span v-if="item.sourcePhotoId" class="history-remix-pill">二创</span>
              <n-tag :type="statusTagType(item.status)" size="small" class="history-tag">
                {{ statusLabel(item.status) }}
              </n-tag>
              <span class="history-snippet">{{ item.prompt.slice(0, 26) }}</span>
            </button>
            <button
              type="button"
              class="history-del"
              :aria-label="`删除这条记录`"
              @click.stop="removeHistory(item.id)"
            >
              <n-icon :component="CloseOutline" size="14" />
            </button>
          </li>
        </ul>
      </section>
    </div>

    <!-- 升级版发布弹窗：直发 + 开源协议 + 季节/校区 + 一键参与主题征集 -->
    <n-modal
      v-model:show="publishOpen"
      preset="card"
      class="publish-modal"
      title="发布到视觉百花画廊"
      :bordered="false"
      :mask-closable="!publishing"
      :close-on-esc="!publishing"
    >
      <div class="publish-body">
        <div class="pub-field">
          <label class="publish-label" for="publish-title">作品标题 *</label>
          <n-input
            id="publish-title"
            v-model:value="publishTitle"
            maxlength="80"
            show-count
            placeholder="给这张作品起个好听的名字"
            :disabled="publishing"
          />
        </div>

        <div class="pub-field">
          <label class="publish-label" for="publish-desc">作品简介（可选）</label>
          <n-input
            id="publish-desc"
            v-model:value="publishDescription"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 3 }"
            maxlength="240"
            placeholder="聊聊你的创作灵感、致敬的校园角落或画面故事…"
            :disabled="publishing"
          />
        </div>

        <div class="pub-row-2">
          <div class="pub-field">
            <label class="publish-label">所属校区</label>
            <n-select
              v-model:value="publishCampus"
              :options="campusOptions"
              clearable
              placeholder="选择校区（可选）"
              :disabled="publishing"
            />
          </div>
          <div class="pub-field">
            <label class="publish-label">画面季节</label>
            <n-select
              v-model:value="publishSeason"
              :options="seasonSelectOptions"
              clearable
              placeholder="选择季节（可选）"
              :disabled="publishing"
            />
          </div>
        </div>

        <div class="pub-field">
          <label class="publish-label">
            开放许可协议
            <small v-if="isShareAlikeLocked" class="pub-lock-hint">（源作品为 SA，已自动锁定）</small>
          </label>
          <div class="license-grid">
            <button
              v-for="lic in licenseOptions"
              :key="lic.code"
              type="button"
              class="lic-card"
              :class="{ 'is-active': publishLicense === lic.code }"
              :disabled="publishing || (isShareAlikeLocked && lic.code !== 'CC-BY-SA-4.0')"
              @click="publishLicense = lic.code"
            >
              <strong>{{ lic.short }}</strong>
              <small>{{ lic.summary }}</small>
            </button>
          </div>
        </div>

        <div v-if="activeChallenges.length > 0" class="pub-field">
          <label class="publish-label">同时投稿到主题征集（可选）</label>
          <n-select
            v-model:value="publishChallengeSlug"
            :options="challengeOptions"
            clearable
            placeholder="选择正在进行的校园主题活动"
            :disabled="publishing"
          />
        </div>

        <label class="publish-check">
          <n-checkbox v-model:checked="publishPromptPublic" :disabled="publishing" />
          <span>公开生成提示词（让校友学习配方、支持「做同款」二创）</span>
        </label>

        <label v-if="generation?.sourcePhotoId" class="publish-check publish-check--required">
          <n-checkbox v-model:checked="publishConsentConfirmed" :disabled="publishing" />
          <span>我确认本二创作品保留原作者署名，并严格遵循源作品 CC 授权条款</span>
        </label>

        <n-alert type="info" :bordered="false" class="publish-note">
          发布后将自动标注「AI 生成」显式角标，下载文件写入 XMP 隐式标识，进入审核队列。
        </n-alert>
      </div>

      <template #footer>
        <div class="publish-footer">
          <n-button :disabled="publishing" @click="publishOpen = false">取消</n-button>
          <n-button
            type="primary"
            :loading="publishing"
            :disabled="!canConfirmPublish"
            @click="submitPublish"
          >
            确认直发并进入审核
          </n-button>
        </div>
      </template>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import { useAuthStore } from '../stores/auth'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import {
  ArrowBackOutline,
  CloseCircleOutline,
  CloseOutline,
  CloudUploadOutline,
  CreateOutline,
  DownloadOutline,
  ImageOutline,
  RefreshOutline,
  SparklesOutline,
  TimeOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import {
  createAigcGeneration,
  createRemixGeneration,
  deleteAigcGeneration,
  fetchAigcImageBlob,
  fetchStudioPresets,
  getAigcConfig,
  getAigcGeneration,
  getAigcQuota,
  listAigcGenerations,
  polishAigcPrompt,
  publishGenerationDirect,
  type AigcConfig,
  type AigcGeneration,
  type AigcGenerationStatus,
  type AigcQuota,
  type AigcQuotaSource,
  type AigcSize,
  type RemixPreset,
  type StudioActiveChallenge,
  type StudioArtStyle,
  type StudioLandmark,
  type StudioLicense,
  type StudioLightMood,
  type StudioPresets,
  type StudioSeason,
} from '../api/aigc'
import { fetchPublicPhotoById, fetchPublicPhotos, type PublicPhoto } from '../api/public'

const auth = useAuthStore()
const guest = computed(() => !auth.isAuthenticated)
const route = useRoute()
const router = useRouter()
const message = useMessage()

const LAST_KEY = 'sakura:aigc-last-generation'
const PROMPT_MAX_FALLBACK = 300

interface QuickRecipe {
  title: string
  summary: string
  landmarkKey: string
  styleKey: string
  seasonKey: string
  lightKey: string
  size: string
  prompt: string
}

const QUICK_RECIPES: QuickRecipe[] = [
  {
    title: '昌平曲面图书馆 · 新海诚樱花暮光',
    summary: 'S形深红横带玻璃幕墙 × 漫天飘落樱花瓣 × 晚霞云层',
    landmarkKey: 'changping_library',
    styleKey: 'anime_shinkai',
    seasonKey: 'Spring',
    lightKey: 'dusk',
    size: 'landscape',
    prompt: '微风吹过草坪，漫天淡粉色樱花瓣缓缓飘过曲面玻璃幕墙，天空铺满紫粉色晚霞与丁达尔光束',
  },
  {
    title: '玉屏山北化初雪 · 透明水彩明信片',
    summary: '水彩晕染雪松远山 × 清冽晴空 × 暖黄路灯小径',
    landmarkKey: 'yuping_mountain',
    styleKey: 'watercolor_soft',
    seasonKey: 'Winter',
    lightKey: 'dawn',
    size: 'portrait',
    prompt: '初雪覆满山脊松柏，山脚校园小径亮着几盏暖黄色路灯，晨雾清透温柔',
  },
  {
    title: '镜湖倒影 · 星夜樱花霓虹',
    summary: '细雨石板路倒影 × 湖面灯火 × 青春二次元夜色',
    landmarkKey: 'mirror_lake',
    styleKey: 'cyber_sakura',
    seasonKey: 'Autumn',
    lightKey: 'night',
    size: 'landscape',
    prompt: '细雨微湿的湖畔步道倒映着樱粉色与靛青色微光，柳枝轻垂，水面波光粼粼',
  },
]

const mode = ref<'inspire' | 'remix'>('inspire')
const config = ref<AigcConfig | null>(null)
const presets = ref<StudioPresets | null>(null)
const configError = ref('')

// 灵感配方状态
const selectedLandmark = ref<string | null>(null)
const selectedStyle = ref<string | null>('anime_shinkai')
const selectedSeason = ref<string | null>(null)
const sampleSeason = computed(() => {
  const key = selectedSeason.value?.toLowerCase()
  return key && ['spring', 'summer', 'autumn', 'winter'].includes(key) ? key : 'spring'
})
const selectedLight = ref<string | null>(null)
const prompt = ref('')
const selectedSize = ref<string>('landscape')
const inspiredFromPhoto = ref<PublicPhoto | null>(null)

// 润色状态
const polishing = ref(false)
const polishError = ref('')
const polishOriginal = ref<string | null>(null)
const preservedElements = ref<string[]>([])

// 实景二创 Remix 状态
const remixSource = ref<PublicPhoto | null>(null)
const remixCandidates = ref<PublicPhoto[]>([])
const pickerLoading = ref(false)
const pickerQuery = ref('')
const remixPreset = ref<string>('anime')
const remixCustomPrompt = ref('')
const remixSize = ref<string>('')

// 预设默认兜底（接口加载前即可渲染）
const landmarks = computed<StudioLandmark[]>(() => presets.value?.landmarks ?? [])
const artStyles = computed<StudioArtStyle[]>(() => presets.value?.art_styles ?? [])
const lightMoods = computed<StudioLightMood[]>(() => presets.value?.light_moods ?? [])
const seasonPresets = computed<StudioSeason[]>(() => presets.value?.seasons ?? [])
const remixPresets = computed<RemixPreset[]>(() =>
  presets.value?.remix_presets?.length
    ? presets.value.remix_presets
    : [
        { key: 'anime', label: '二次元樱花动画风', desc: '新海诚通透天空与细腻赛璐璐质感' },
        { key: 'sakura_bloom', label: '樱花满开春日限定', desc: '校园瞬间覆满盛放樱花与飘落花瓣' },
        { key: 'first_snow', label: '北化初雪冬日静谧', desc: '银装素裹与暖黄路灯治愈对比' },
        { key: 'watercolor', label: '日系水彩手绘插画', desc: '纸纹晕染、明信片水彩画风' },
        { key: 'cyber_night', label: '霓虹夜色校园', desc: '雨后倒影、樱粉与靛青星夜霓虹' },
        { key: 'custom', label: '自定义风格', desc: '自由输入二次创作氛围描述' },
      ],
)
const activeChallenges = computed<StudioActiveChallenge[]>(() => presets.value?.active_challenges ?? [])
const licenseOptions = computed<StudioLicense[]>(() =>
  presets.value?.licenses?.length
    ? presets.value.licenses
    : [
        { code: 'CC-BY-4.0', short: 'CC-BY 4.0', label: 'CC-BY 4.0 署名', summary: '署名即可自由分享与二创', allows_remix: true, share_alike: false },
        { code: 'CC-BY-SA-4.0', short: 'CC-BY-SA 4.0', label: 'CC-BY-SA 4.0 相同方式共享', summary: '署名且衍生作品须用相同协议', allows_remix: true, share_alike: true },
        { code: 'CC0', short: 'CC0', label: 'CC0 公共领域', summary: '无限制开放共享', allows_remix: true, share_alike: false },
        { code: 'BUCT-NC', short: '北化校园非商用', label: '北化校园非商用', summary: '校内学习社团非商业使用', allows_remix: true, share_alike: false },
        { code: 'ARR', short: '保留所有权利', label: '保留所有权利', summary: '仅限站内欣赏，禁止未经授权二创', allows_remix: false, share_alike: false },
      ],
)

const preferredChallengeSlug = ref<string | null>(null)
function togglePreferredChallenge(slug: string) {
  preferredChallengeSlug.value = preferredChallengeSlug.value === slug ? null : slug
}

const promptMax = computed(() => config.value?.promptMax || PROMPT_MAX_FALLBACK)
const estSeconds = computed(() => config.value?.estSeconds || 60)

const draftRetentionNote = computed(() => {
  const successDays = config.value?.successRetentionDays ?? 7
  const failedDays = config.value?.failedRetentionDays ?? 3
  if (successDays === 0 && failedDays === 0) return '草稿长期保存，可随时在底部胶片带预览或删除'
  const success = successDays > 0 ? `成功草稿保留 ${successDays} 天` : '成功草稿不自动清理'
  const failed = failedDays > 0 ? `失败记录保留 ${failedDays} 天` : '失败记录不自动清理'
  return `${success}，${failed}；发布到画廊后永久收藏`
})

const sizes = computed<AigcSize[]>(() => {
  if (config.value?.sizes?.length) return config.value.sizes
  return [
    { key: 'square', label: '方图', width: 1328, height: 1328, ratio: '1:1' },
    { key: 'landscape', label: '横图', width: 1664, height: 928, ratio: '16:9' },
    { key: 'portrait', label: '竖图', width: 928, height: 1664, ratio: '9:16' },
  ]
})

const activeRecipeChips = computed(() => {
  const chips: Array<{ key: string; text: string }> = []
  const lm = landmarks.value.find((i) => i.key === selectedLandmark.value)
  if (lm) chips.push({ key: 'lm', text: `📍 ${lm.name}` })
  const st = artStyles.value.find((i) => i.key === selectedStyle.value)
  if (st) chips.push({ key: 'st', text: `🎨 ${st.short}` })
  const sn = seasonPresets.value.find((i) => i.key === selectedSeason.value)
  if (sn) chips.push({ key: 'sn', text: `🌸 ${sn.label}` })
  const lt = lightMoods.value.find((i) => i.key === selectedLight.value)
  if (lt) chips.push({ key: 'lt', text: `☀️ ${lt.label}` })
  return chips
})

// 额度
const quota = ref<AigcQuota | null>(null)
const unlimited = computed(() => quota.value?.unlimited === true)
const dailyLimit = computed(() => quota.value?.dailyLimit ?? config.value?.dailyLimit ?? 3)
const dailyRemaining = computed(() => quota.value?.dailyRemaining ?? 0)
const bonusRemaining = computed(() => quota.value?.bonusRemaining ?? 0)
const bonusTotal = computed(() => quota.value?.bonusTotal ?? 0)
const quotaLeft = computed(() =>
  unlimited.value ? Number.POSITIVE_INFINITY : (quota.value?.totalRemaining ?? 0),
)
const quotaNote = computed(() => {
  if (guest.value) return '试配不消耗额度，前往登录时会暂存配方 30 分钟。'
  if (unlimited.value) return `管理员账号 · 额度不限 · 失败不扣额度`
  if (dailyRemaining.value > 0) {
    const bonus = bonusRemaining.value > 0 ? ` · 另有赠送 ${bonusRemaining.value} 张` : ''
    return `今日剩 ${dailyRemaining.value} 张基础额度${bonus} · 生成失败不计入消耗`
  }
  if (bonusRemaining.value > 0) {
    return `今日基础额度已用完，本次将使用赠送池（剩 ${bonusRemaining.value} 张）`
  }
  return `今天的 ${dailyLimit.value} 张基础额度已用完，次日 0 点重置`
})

// 生成画布状态
const stage = ref<'idle' | 'loading' | 'succeeded' | 'failed'>('idle')
const submitting = ref(false)
const generation = ref<AigcGeneration | null>(null)
const errorText = ref('')
const imageBlob = ref<Blob | null>(null)
const imageUrl = ref('')
const startedAt = ref(0)
const elapsed = ref(0)

const latencyText = computed(() => {
  const ms = generation.value?.latencyMs
  if (!ms) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} 秒` : `${Math.round(ms)} 毫秒`
})

const progressPercent = computed(() => {
  const est = Math.max(25, estSeconds.value)
  return Math.min(94, Math.max(8, Math.round((elapsed.value / est) * 92)))
})

const progressPhaseText = computed(() => {
  if (generation.value?.status === 'queued') return '正在分配 GPU 创作节点…'
  if (elapsed.value < 12) return '正在解析校园建筑轮廓与樱花配色方案…'
  if (elapsed.value < 35) return '正在细化光影层次与二次元笔触…'
  return '正在进行最终高分辨率精修，即将呈现…'
})

const generating = computed(() => stage.value === 'loading' && !!generation.value)
const canEditPrompt = computed(() => (guest.value || !!config.value?.enabled) && !submitting.value && !polishing.value)
const canGenerate = computed(
  () => canEditPrompt.value && (guest.value || quotaLeft.value > 0),
)
const canSubmitInspire = computed(
  () => prompt.value.trim().length >= 2 || Boolean(selectedLandmark.value || selectedStyle.value),
)
const canSubmitRemix = computed(() => {
  if (!remixSource.value) return false
  if (remixPreset.value === 'custom' && remixCustomPrompt.value.trim().length < 2) return false
  return true
})
const canPolish = computed(
  () =>
    canEditPrompt.value &&
    prompt.value.trim().length >= 2 &&
    prompt.value.trim().length <= promptMax.value,
)

// 历史胶片带
const history = ref<AigcGeneration[]>([])
const historyLoading = ref(false)
const historyThumbs = ref<Record<string, string>>({})
const historyUrls = new Map<string, string>()

// 发布对话框
const publishOpen = ref(false)
const publishTitle = ref('')
const publishDescription = ref('')
const publishCampus = ref<string | null>(null)
const publishSeason = ref<string | null>(null)
const publishLicense = ref<string>('CC-BY-4.0')
const publishChallengeSlug = ref<string | null>(null)
const publishPromptPublic = ref(true)
const publishConsentConfirmed = ref(true)
const publishing = ref(false)
const publishSourceLicense = ref<string | null>(null)

const isShareAlikeLocked = computed(
  () => Boolean(generation.value?.sourcePhotoId) && publishSourceLicense.value === 'CC-BY-SA-4.0',
)
const canConfirmPublish = computed(() => {
  if (!publishTitle.value.trim()) return false
  if (generation.value?.sourcePhotoId && !publishConsentConfirmed.value) return false
  return true
})

const campusOptions = computed(() =>
  (presets.value?.campuses?.length ? presets.value.campuses : ['昌平校区', '朝阳校区', '海淀校区']).map((c) => ({
    label: c,
    value: c,
  })),
)
const seasonSelectOptions = computed(() => [
  { label: '春季', value: 'Spring' },
  { label: '夏季', value: 'Summer' },
  { label: '秋季', value: 'Autumn' },
  { label: '冬季', value: 'Winter' },
])
const challengeOptions = computed(() =>
  activeChallenges.value.map((c) => ({ label: c.title, value: c.slug })),
)

let pollTimer: number | undefined
let elapsedTimer: number | undefined
let pollGenerationId = ''

/* --------------------------- 工具函数 --------------------------- */

const STATUS_LABEL: Record<AigcGenerationStatus, string> = {
  queued: '排队中',
  running: '绘制中',
  succeeded: '已完成',
  failed: '失败',
}

function statusLabel(status: AigcGenerationStatus): string {
  return STATUS_LABEL[status] || status
}

function statusTagType(status: AigcGenerationStatus): 'default' | 'info' | 'success' | 'error' | 'warning' {
  if (status === 'succeeded') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'running') return 'info'
  return 'warning'
}

function describeError(error: unknown, fallback: string): string {
  const anyError = error as { response?: { status?: number; data?: { detail?: unknown } }; message?: string }
  const status = anyError?.response?.status
  const detail = anyError?.response?.data?.detail
  let text = ''
  if (typeof detail === 'string') text = detail
  else if (Array.isArray(detail)) {
    text = detail
      .map((item) => (typeof item === 'string' ? item : (item as { msg?: string })?.msg || ''))
      .filter(Boolean)
      .join('；')
  }
  if (status === 401) return '登录状态已失效，请重新登录后再试。'
  if (status === 403) return text || '没有权限执行该操作。'
  if (status === 409) return text || '当前状态不允许这个操作。'
  if (status === 422) return text || '提交的内容不符合要求，请检查后重试。'
  if (status === 429) {
    if (/额度|次数|limit|daily/i.test(text)) return text || '今天的生成额度已用完，明天 0 点重置。'
    return '请求过于频繁，请稍后再试。'
  }
  if (status === 503) return text || 'AI 创作台暂未开启，请稍后再来。'
  if (text) return text
  return anyError?.message || fallback
}

function stopPolling() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
  pollGenerationId = ''
}

function stopElapsed() {
  if (elapsedTimer) {
    window.clearInterval(elapsedTimer)
    elapsedTimer = undefined
  }
}

function startElapsedTimer(reset = false) {
  stopElapsed()
  if (reset || !startedAt.value) {
    startedAt.value = Date.now()
    elapsed.value = 0
  } else {
    elapsed.value = Math.max(0, Math.round((Date.now() - startedAt.value) / 1000))
  }
  elapsedTimer = window.setInterval(() => {
    if (!startedAt.value) return
    elapsed.value = Math.max(0, Math.round((Date.now() - startedAt.value) / 1000))
  }, 1000)
}

function revokeImageUrl() {
  if (imageUrl.value) {
    URL.revokeObjectURL(imageUrl.value)
    imageUrl.value = ''
  }
  imageBlob.value = null
}

function revokeHistoryUrls() {
  for (const url of historyUrls.values()) URL.revokeObjectURL(url)
  historyUrls.clear()
  historyThumbs.value = {}
}

function setThumb(id: string, blob: Blob) {
  const old = historyUrls.get(id)
  if (old) URL.revokeObjectURL(old)
  const url = URL.createObjectURL(blob)
  historyUrls.set(id, url)
  historyThumbs.value = { ...historyThumbs.value, [id]: url }
}

async function loadThumbFor(item: AigcGeneration) {
  if (item.status !== 'succeeded' || historyThumbs.value[item.id]) return
  try {
    const blob = await fetchAigcImageBlob(item.id)
    if (!historyUrls.has(item.id)) setThumb(item.id, blob)
  } catch {
    /* 缩略图静默失败 */
  }
}

function rememberLastId(id: string | null) {
  try {
    if (id) localStorage.setItem(LAST_KEY, id)
    else localStorage.removeItem(LAST_KEY)
  } catch {
    /* ignore */
  }
}

/* --------------------------- 交互操作 --------------------------- */

function switchMode(next: 'inspire' | 'remix') {
  mode.value = next
  if (next === 'remix' && !remixSource.value && remixCandidates.value.length === 0) {
    void loadRemixCandidates()
  }
}

function toggleLandmark(lm: StudioLandmark) {
  selectedLandmark.value = selectedLandmark.value === lm.key ? null : lm.key
}

function applyQuickRecipe(qr: QuickRecipe) {
  mode.value = 'inspire'
  clearPolishProposal()
  selectedLandmark.value = qr.landmarkKey
  selectedStyle.value = qr.styleKey
  selectedSeason.value = qr.seasonKey
  selectedLight.value = qr.lightKey
  selectedSize.value = qr.size
  prompt.value = qr.prompt
  message.success(`已套用配方：${qr.title}`)
}

async function loadRemixCandidates() {
  pickerLoading.value = true
  try {
    const page = await fetchPublicPhotos({
      open_only: true,
      kind: 'photo',
      search: pickerQuery.value.trim() || undefined,
      limit: 12,
      sort_by: 'published_at',
      sort_order: 'desc',
    })
    remixCandidates.value = page.items.filter(
      (p) => p.privacyLevel !== 'sensitive' && p.license !== 'ARR',
    )
  } catch {
    remixCandidates.value = []
  } finally {
    pickerLoading.value = false
  }
}

function selectRemixSource(photo: PublicPhoto) {
  remixSource.value = photo
}

function clearRemixSource() {
  remixSource.value = null
  if (remixCandidates.value.length === 0) void loadRemixCandidates()
}

/* --------------------------- 数据加载 --------------------------- */

async function loadConfig() {
  configError.value = ''
  try {
    const [cfg, stPresets] = await Promise.all([
      getAigcConfig(),
      fetchStudioPresets().catch(() => null),
    ])
    config.value = cfg
    if (stPresets) presets.value = stPresets
    if (!cfg.sizes.some((s) => s.key === selectedSize.value) && cfg.sizes[0]) {
      selectedSize.value = cfg.sizes[0].key
    }
  } catch (error) {
    config.value = null
    configError.value = describeError(error, '创作台配置加载失败，请稍后重试。')
  }
}

async function refreshQuota() {
  try {
    quota.value = await getAigcQuota()
  } catch {
    /* silent */
  }
}

function consumeQuotaLocally(source: AigcQuotaSource) {
  const current = quota.value
  if (!current || current.unlimited || source === 'unlimited') return
  const next = { ...current }
  if (source === 'bonus') {
    next.bonusUsed += 1
    next.bonusRemaining = Math.max(0, next.bonusRemaining - 1)
  } else {
    next.dailyUsed += 1
    next.dailyRemaining = Math.max(0, next.dailyRemaining - 1)
  }
  next.totalRemaining = next.dailyRemaining + next.bonusRemaining
  quota.value = next
}

async function loadHistory() {
  if (guest.value) return
  historyLoading.value = true
  try {
    const data = await listAigcGenerations(18)
    if (disposed || guest.value) return
    quota.value = data.quota
    history.value = data.items
    for (const item of data.items) void loadThumbFor(item)
  } catch {
    history.value = []
  } finally {
    historyLoading.value = false
  }
}

/* --------------------------- 润色 & 生成 --------------------------- */

function clearPolishProposal() {
  polishError.value = ''
  polishOriginal.value = null
  preservedElements.value = []
}

async function polishCurrentPrompt() {
  if (!requireLogin()) return
  const source = prompt.value.trim()
  if (source.length < 2) {
    polishError.value = '先写至少 2 个字，再使用 AI 润色。'
    return
  }
  if (polishing.value || submitting.value) return
  polishing.value = true
  polishError.value = ''
  try {
    const result = await polishAigcPrompt(source)
    if (prompt.value.trim() !== source) {
      polishError.value = '描述已变化，未覆盖当前内容；请确认后重新润色。'
      return
    }
    polishOriginal.value = polishOriginal.value ?? source
    prompt.value = result.polishedPrompt
    preservedElements.value = result.preservedElements
  } catch (error) {
    polishError.value = describeError(error, '润色失败，原描述未修改，仍可正常生成。')
  } finally {
    polishing.value = false
  }
}

function restoreOriginalPrompt() {
  if (polishOriginal.value === null) return
  prompt.value = polishOriginal.value
  clearPolishProposal()
}

function clearGenerationState() {
  stopPolling()
  stopElapsed()
  revokeImageUrl()
  generation.value = null
  errorText.value = ''
  elapsed.value = 0
  startedAt.value = 0
  stage.value = 'idle'
  rememberLastId(null)
}

async function loadImageFor(generationId: string) {
  revokeImageUrl()
  try {
    const blob = await fetchAigcImageBlob(generationId)
    imageBlob.value = blob
    imageUrl.value = URL.createObjectURL(blob)
    if (!historyUrls.has(generationId)) setThumb(generationId, blob)
  } catch (error) {
    errorText.value = describeError(error, '草稿图加载失败，请刷新重试。')
  }
}

function upsertHistory(item: AigcGeneration) {
  const idx = history.value.findIndex((x) => x.id === item.id)
  if (idx >= 0) {
    const copy = history.value.slice()
    copy[idx] = item
    history.value = copy
  } else {
    history.value = [item, ...history.value].slice(0, 18)
  }
}

async function pollOnce(id: string) {
  if (pollGenerationId !== id) return
  try {
    const latest = await getAigcGeneration(id)
    if (pollGenerationId !== id) return
    if (!latest) {
      clearGenerationState()
      return
    }
    generation.value = latest
    upsertHistory(latest)
    if (latest.status === 'succeeded') {
      stopPolling()
      stopElapsed()
      stage.value = 'succeeded'
      await loadImageFor(latest.id)
      void refreshQuota()
      return
    }
    if (latest.status === 'failed') {
      stopPolling()
      stopElapsed()
      stage.value = 'failed'
      errorText.value = latest.error || '生成失败，不消耗本次额度，请重试。'
      void refreshQuota()
      return
    }
    pollTimer = window.setTimeout(() => void pollOnce(id), 3000)
  } catch (error) {
    if (pollGenerationId !== id) return
    const status = (error as { response?: { status?: number } })?.response?.status
    if (status === 404 || status === 401 || status === 403) {
      stopPolling()
      stopElapsed()
      stage.value = 'failed'
      errorText.value = describeError(error, '任务状态读取失败。')
      return
    }
    pollTimer = window.setTimeout(() => void pollOnce(id), 4500)
  }
}

function beginTracking(item: AigcGeneration, resetTimer = true) {
  stopPolling()
  revokeImageUrl()
  generation.value = item
  upsertHistory(item)
  rememberLastId(item.id)
  errorText.value = ''

  if (item.status === 'succeeded') {
    stopElapsed()
    stage.value = 'succeeded'
    void loadImageFor(item.id)
    return
  }
  if (item.status === 'failed') {
    stopElapsed()
    stage.value = 'failed'
    errorText.value = item.error || '生成失败，请稍后重试。'
    return
  }
  stage.value = 'loading'
  if (item.createdAt && !resetTimer) {
    const ts = Date.parse(item.createdAt)
    startedAt.value = Number.isFinite(ts) ? ts : Date.now()
    startElapsedTimer(false)
  } else {
    startElapsedTimer(true)
  }
  pollGenerationId = item.id
  pollTimer = window.setTimeout(() => void pollOnce(item.id), 2500)
}

async function startGenerate() {
  if (!requireLogin()) return
  if (!canGenerate.value || !canSubmitInspire.value) return
  const text = prompt.value.trim()
  const lm = landmarks.value.find((i) => i.key === selectedLandmark.value)
  const fallbackText = text || `${lm?.name || '北化校园'}风景画面`

  submitting.value = true
  errorText.value = ''
  try {
    const created = await createAigcGeneration(fallbackText, selectedSize.value, {
      landmarkKey: selectedLandmark.value,
      styleKey: selectedStyle.value,
      seasonKey: selectedSeason.value,
      lightKey: selectedLight.value,
    })
    consumeQuotaLocally(created.quotaSource)
    beginTracking(created, true)
  } catch (error) {
    const msg = describeError(error, '提交创作任务失败，请稍后重试。')
    message.error(msg)
    void refreshQuota()
  } finally {
    submitting.value = false
  }
}

async function startRemix() {
  if (!requireLogin()) return
  if (!canGenerate.value || !canSubmitRemix.value || !remixSource.value) return
  submitting.value = true
  errorText.value = ''
  try {
    const created = await createRemixGeneration({
      sourcePhotoId: remixSource.value.id,
      stylePreset: remixPreset.value,
      customPrompt: remixCustomPrompt.value.trim() || undefined,
      size: remixSize.value || undefined,
    })
    consumeQuotaLocally(created.quotaSource)
    beginTracking(created, true)
  } catch (error) {
    const msg = describeError(error, '发起校园 AI 二创失败，请稍后重试。')
    message.error(msg)
    void refreshQuota()
  } finally {
    submitting.value = false
  }
}

function regenerateCurrent() {
  if (generation.value?.sourcePhotoId && remixSource.value?.id === generation.value.sourcePhotoId) {
    void startRemix()
    return
  }
  if (mode.value === 'remix' && remixSource.value) {
    void startRemix()
    return
  }
  void startGenerate()
}

function cancelToIdle() {
  stopPolling()
  stopElapsed()
  stage.value = 'idle'
}

function downloadDraftImage() {
  if (!imageBlob.value || !generation.value) return
  const url = URL.createObjectURL(imageBlob.value)
  const a = document.createElement('a')
  a.href = url
  a.download = `sakura-studio-${generation.value.id.slice(0, 8)}.png`
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function openHistoryItem(item: AigcGeneration) {
  if (item.sourcePhotoId) {
    mode.value = 'remix'
    if (remixSource.value?.id !== item.sourcePhotoId) {
      fetchPublicPhotoById(item.sourcePhotoId)
        .then((p) => {
          remixSource.value = p
        })
        .catch(() => {})
    }
  } else {
    prompt.value = item.prompt
    if (sizes.value.some((s) => s.key === item.size)) selectedSize.value = item.size
  }
  beginTracking(item, false)
}

async function removeHistory(id: string) {
  try {
    await deleteAigcGeneration(id)
    history.value = history.value.filter((x) => x.id !== id)
    const oldUrl = historyUrls.get(id)
    if (oldUrl) {
      URL.revokeObjectURL(oldUrl)
      historyUrls.delete(id)
      const nextThumbs = { ...historyThumbs.value }
      delete nextThumbs[id]
      historyThumbs.value = nextThumbs
    }
    if (generation.value?.id === id) clearGenerationState()
    message.success('已删除该草稿')
    void refreshQuota()
  } catch (error) {
    message.error(describeError(error, '删除失败，请稍后再试。'))
  }
}

function removeCurrent() {
  if (!generation.value) return
  void removeHistory(generation.value.id)
}

/* --------------------------- 发布弹窗 --------------------------- */

async function openPublish() {
  if (!requireLogin()) return
  if (!generation.value) return
  const lm = landmarks.value.find((i) => i.key === selectedLandmark.value)
  const st = artStyles.value.find((i) => i.key === selectedStyle.value)

  publishSourceLicense.value = null
  if (generation.value.sourcePhotoId) {
    let src = remixSource.value
    if (!src || src.id !== generation.value.sourcePhotoId) {
      try {
        src = await fetchPublicPhotoById(generation.value.sourcePhotoId)
        remixSource.value = src
      } catch {
        src = null
      }
    }
    publishSourceLicense.value = src?.license || null
    publishTitle.value = src ? `${src.title} · AI 二创` : '北化实景 AI 二创'
    publishCampus.value = src?.campus || null
    publishSeason.value = mapSeasonToEnum(src?.season)
    publishLicense.value = src?.license === 'CC-BY-SA-4.0' ? 'CC-BY-SA-4.0' : 'CC-BY-4.0'
  } else {
    const autoTitle = lm && st
      ? `${lm.name} · ${st.short}`
      : (generation.value.prompt || prompt.value).trim().replace(/[。！!？?，,\s]+$/, '').slice(0, 26) || '樱花 AI 创作'
    publishTitle.value = autoTitle
    publishCampus.value = lm?.campus && lm.campus !== '通用' ? lm.campus : null
    publishSeason.value = selectedSeason.value || null
    publishLicense.value = 'CC-BY-4.0'
  }

  publishDescription.value = ''
  publishChallengeSlug.value = preferredChallengeSlug.value || null
  publishPromptPublic.value = true
  publishConsentConfirmed.value = true
  publishOpen.value = true
}

function mapSeasonToEnum(label: string | null | undefined): string | null {
  if (!label) return null
  if (label.includes('春') || label.toLowerCase() === 'spring') return 'Spring'
  if (label.includes('夏') || label.toLowerCase() === 'summer') return 'Summer'
  if (label.includes('秋') || label.toLowerCase() === 'autumn') return 'Autumn'
  if (label.includes('冬') || label.toLowerCase() === 'winter') return 'Winter'
  return null
}

async function submitPublish() {
  if (!requireLogin()) return
  if (!generation.value || !canConfirmPublish.value) return
  publishing.value = true
  try {
    const res = await publishGenerationDirect(generation.value.id, {
      title: publishTitle.value.trim(),
      description: publishDescription.value.trim() || undefined,
      promptPublic: publishPromptPublic.value,
      license: isShareAlikeLocked.value ? 'CC-BY-SA-4.0' : publishLicense.value,
      consentConfirmed: publishConsentConfirmed.value,
      challengeSlug: publishChallengeSlug.value || undefined,
      season: publishSeason.value || undefined,
      campus: publishCampus.value || undefined,
    })
    publishOpen.value = false
    message.success(res.message || '发布成功，作品已进入审核队列！')
    void router.push(`/photo/${res.photo_id}`)
  } catch (error) {
    message.error(describeError(error, '发布失败，请稍后重试。'))
  } finally {
    publishing.value = false
  }
}

/* --------------------------- 生命周期 & 深链恢复 --------------------------- */

async function hydrateFromRouteQuery() {
  const remixId = typeof route.query.remix === 'string' ? route.query.remix.trim() : ''
  const fromId = typeof route.query.from === 'string' ? route.query.from.trim() : ''
  const challengeSlug = typeof route.query.challenge === 'string' ? route.query.challenge.trim() : ''

  if (challengeSlug) {
    preferredChallengeSlug.value = challengeSlug
  }

  if (remixId) {
    mode.value = 'remix'
    try {
      const photo = await fetchPublicPhotoById(remixId)
      remixSource.value = photo
    } catch {
      message.warning('未找到指定的二创源作品，可在下方列表重新挑选')
      void loadRemixCandidates()
    }
    return
  }

  const landmark = route.query.landmark
  if (typeof landmark === 'string' && landmarks.value.some(item => item.key === landmark)) {
    mode.value = 'inspire'
    selectedLandmark.value = landmark
  }

  if (fromId) {
    mode.value = 'inspire'
    try {
      const photo = await fetchPublicPhotoById(fromId)
      inspiredFromPhoto.value = photo
      if (photo.aigcPrompt) {
        prompt.value = photo.aigcPrompt.slice(0, promptMax.value)
      }
      if (photo.width && photo.height) {
        const r = photo.width / photo.height
        if (r > 1.15) selectedSize.value = 'landscape'
        else if (r < 0.85) selectedSize.value = 'portrait'
        else selectedSize.value = 'square'
      }
    } catch {
      /* silent */
    }
  }
}

async function resumeLastGeneration() {
  let savedId: string | null = null
  try {
    savedId = localStorage.getItem(LAST_KEY)
  } catch {
    savedId = null
  }
  const active =
    (savedId && history.value.find((x) => x.id === savedId)) ||
    history.value.find((x) => x.status === 'running' || x.status === 'queued')
  if (active && (active.status === 'running' || active.status === 'queued')) {
    beginTracking(active, false)
  }
}

const DRAFT_KEY = 'sakura:studio-draft'
const DRAFT_TTL = 30 * 60 * 1000
function studioDraft() {
  return {
    mode: mode.value, landmark: selectedLandmark.value, style: selectedStyle.value,
    season: selectedSeason.value, light: selectedLight.value, size: selectedSize.value, prompt: prompt.value,
    challenge: preferredChallengeSlug.value, remixId: remixSource.value?.id ?? null,
    preset: remixPreset.value, remixPrompt: remixCustomPrompt.value, remixSize: remixSize.value,
  }
}
type StudioDraft = ReturnType<typeof studioDraft>

function saveDraft(draft: StudioDraft) {
  sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ savedAt: Date.now(), draft }))
}

function takeDraft(): StudioDraft | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_KEY)
    if (!raw) return null
    sessionStorage.removeItem(DRAFT_KEY)
    const { savedAt, draft } = JSON.parse(raw)
    const age = Date.now() - savedAt
    if (!Number.isFinite(savedAt) || age < 0 || age >= DRAFT_TTL) return null
    if (!draft || !['inspire', 'remix'].includes(draft.mode)) return null
    if (['prompt', 'size', 'preset', 'remixPrompt', 'remixSize'].some(k => typeof draft[k] !== 'string')) return null
    if (['landmark', 'style', 'season', 'light', 'challenge', 'remixId'].some(k =>
      draft[k] !== null && typeof draft[k] !== 'string')) return null
    return draft
  } catch {
    return null
  }
}

function requireLogin() {
  if (!guest.value) return true
  try {
    saveDraft(studioDraft())
    message.info('已暂存配方，请登录后确认创作')
  } catch {
    message.warning('浏览器无法暂存配方，请在登录后重新选择')
  }
  void router.push({ path: '/login', query: { redirect: '/create' } })
  return false
}

async function restoreStudioDraft(draft: StudioDraft) {
  mode.value = draft.mode
  selectedLandmark.value = draft.landmark
  selectedStyle.value = draft.style
  selectedSeason.value = draft.season
  selectedLight.value = draft.light
  if (sizes.value.some(size => size.key === draft.size)) selectedSize.value = draft.size
  prompt.value = draft.prompt.slice(0, promptMax.value)
  preferredChallengeSlug.value = draft.challenge
  remixPreset.value = draft.preset
  remixCustomPrompt.value = draft.remixPrompt.slice(0, promptMax.value)
  remixSize.value = draft.remixSize
  message.success('已恢复试配内容，确认后再开始生成')
  if (draft.remixId) {
    remixSource.value = await fetchPublicPhotoById(draft.remixId).catch(() => null)
  }
  if (draft.mode === 'remix' && !remixSource.value) void loadRemixCandidates()
}

let disposed = false
onMounted(async () => {
  await Promise.all([loadConfig(), auth.whenReady()])
  if (disposed) return
  if (guest.value) {
    await hydrateFromRouteQuery()
    return
  }
  const draft = takeDraft()
  await Promise.all([
    loadHistory(),
    draft && !route.query.from && !route.query.remix && !route.query.challenge && !route.query.landmark
      ? restoreStudioDraft(draft)
      : hydrateFromRouteQuery(),
  ])
  if (!disposed && !guest.value) await resumeLastGeneration()
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
  stopElapsed()
  revokeImageUrl()
  revokeHistoryUrls()
})
</script>

<style scoped>
.studio-page {
  min-height: calc(100vh - 64px);
  background:
    radial-gradient(960px 460px at 88% -4%, rgba(232, 98, 140, 0.14), transparent 64%),
    radial-gradient(640px 360px at 6% 12%, rgba(214, 232, 247, 0.28), transparent 60%),
    var(--ground);
  padding-bottom: clamp(48px, 6vw, 88px);
}

.studio-wrap {
  max-width: 1360px;
  margin: 0 auto;
  padding: clamp(18px, 2.5vw, 32px) clamp(16px, 3vw, 36px) 0;
}

/* 顶部导航栏 */
.studio-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}

.studio-crumbs {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: var(--fs-sm);
  color: var(--muted);
}

.crumb-back {
  width: 34px;
  height: 34px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--surface);
  border: 1px solid var(--line);
  color: var(--ink);
  transition: border-color 0.2s, transform 0.2s;
}

.crumb-back:hover {
  border-color: var(--sakura);
  transform: translateX(-2px);
}

.studio-crumbs nav {
  display: flex;
  align-items: center;
  gap: 8px;
}

.studio-crumbs a:hover {
  color: var(--sakura-deep);
}

.studio-top-links {
  display: flex;
  align-items: center;
  gap: 8px;
}

.top-pill {
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 13px;
  font-weight: 500;
  transition: all 0.2s;
}

.top-pill:hover {
  border-color: var(--sakura);
  color: var(--sakura-deep);
}

.top-pill--accent {
  background: var(--sakura-mist);
  border-color: rgba(201, 58, 99, 0.22);
  color: var(--sakura-deep);
}

/* Hero */
.studio-hero {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  flex-wrap: wrap;
  margin-bottom: 20px;
}

.studio-hero-copy {
  max-width: 720px;
}

.studio-eyebrow {
  font-size: 12px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--sakura-deep);
  font-weight: 600;
  margin: 0 0 6px;
}

.studio-title {
  margin: 0;
  font-family: var(--display);
  font-size: clamp(34px, 4.6vw, 56px);
  font-weight: 400;
  line-height: 1.12;
  color: var(--ink);
}

.studio-lead {
  margin: 10px 0 0;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.75;
}

.quota-dock {
  flex: none;
  min-width: 240px;
  padding: 14px 18px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.85);
  backdrop-filter: blur(10px);
  border: 1px solid var(--line);
  box-shadow: 0 10px 28px rgba(74, 43, 53, 0.05);
}

.quota-dock-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 4px;
}

.quota-label {
  font-size: 12px;
  color: var(--muted);
}

.quota-val {
  font-size: 18px;
  color: var(--sakura-deep);
  font-variant-numeric: tabular-nums;
}

.quota-val.is-empty {
  color: #b5455b;
}

.quota-val--bonus {
  color: #2f7d63;
}

.quota-dock-meta {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  display: flex;
  gap: 6px;
  font-size: 11px;
  color: var(--faint);
}

/* 进行中主题征集条 */
.challenge-ribbon {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 16px;
  margin-bottom: 18px;
  border-radius: 16px;
  background: linear-gradient(90deg, rgba(255, 215, 228, 0.45), rgba(255, 246, 249, 0.9));
  border: 1px solid rgba(201, 58, 99, 0.16);
}

.ribbon-badge {
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--sakura-deep);
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}

.ribbon-items {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex: 1;
}

.ribbon-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}

.ribbon-chip.is-selected {
  border-color: var(--sakura-deep);
  background: var(--sakura-pale);
  color: var(--sakura-deep);
}

.ribbon-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--sakura);
}

.ribbon-action {
  color: var(--sakura-deep);
  font-weight: 500;
}

.ribbon-link {
  font-size: 12px;
  color: var(--sakura-deep);
  font-weight: 600;
}

.inspired-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 16px;
  margin-bottom: 16px;
  border-radius: 14px;
  background: #edf8f4;
  border: 1px solid #c5e8da;
  color: #245a46;
  font-size: 13px;
}

.inspired-clear {
  background: transparent;
  border: none;
  color: #245a46;
  font-weight: 600;
  cursor: pointer;
}

.studio-alert {
  margin-bottom: 16px;
  border-radius: 14px;
}

/* 双栏主区 */
.studio-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) minmax(0, 0.92fr);
  gap: clamp(18px, 2.4vw, 28px);
  align-items: start;
}

.deck-card,
.stage-card {
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--line);
  border-radius: 24px;
  padding: clamp(18px, 2.2vw, 26px);
  box-shadow: 0 14px 36px rgba(74, 43, 53, 0.05);
}

.stage-card {
  position: sticky;
  top: 82px;
  min-height: 540px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

/* 双模式切换 */
.mode-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding: 6px;
  border-radius: 18px;
  background: var(--sakura-mist);
  border: 1px solid var(--line);
  margin-bottom: 20px;
}

.mode-tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  border-radius: 14px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  text-align: left;
  transition: all 0.2s;
}

.mode-tab.is-active {
  background: var(--surface);
  border-color: rgba(201, 58, 99, 0.22);
  color: var(--ink);
  box-shadow: 0 6px 18px rgba(201, 58, 99, 0.08);
}

.mode-tab-title {
  font-size: 14px;
  font-weight: 700;
}

.mode-tab-sub {
  font-size: 11px;
  color: var(--faint);
}

.mode-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.recipe-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.recipe-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.recipe-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ink);
}

.recipe-head h3 small {
  font-weight: 400;
  color: var(--faint);
  font-size: 12px;
  margin-left: 4px;
}

.recipe-reset,
.recipe-link {
  background: none;
  border: none;
  padding: 0;
  font-size: 12px;
  color: var(--sakura-deep);
  cursor: pointer;
  font-weight: 500;
}

.char-count {
  font-size: 12px;
  color: var(--faint);
  font-variant-numeric: tabular-nums;
}

/* 校园地标网格 */
.landmark-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.landmark-card {
  text-align: left;
  padding: 10px 12px;
  border-radius: 14px;
  border: 1.5px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  transition: all 0.2s;
}

.landmark-card:hover:not(:disabled) {
  border-color: var(--card-accent, var(--sakura));
  transform: translateY(-1px);
}

.landmark-card.is-active {
  border-color: var(--card-accent, var(--sakura-deep));
  background: var(--card-tint, var(--sakura-mist));
  box-shadow: 0 6px 16px rgba(201, 58, 99, 0.1);
}

.landmark-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.landmark-name {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}

.landmark-tag {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.85);
  color: var(--card-accent, var(--sakura-deep));
  border: 1px solid rgba(74, 43, 53, 0.08);
  flex: none;
}

.landmark-desc {
  margin: 4px 0 0;
  font-size: 11px;
  line-height: 1.45;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* 画风卡 */
.style-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.style-pill-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  text-align: left;
  padding: 9px 10px;
  border-radius: 14px;
  border: 1.5px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  transition: all 0.2s;
}

.style-pill-card:hover:not(:disabled) {
  border-color: var(--card-accent, var(--sakura));
}

.style-pill-card.is-active {
  border-color: var(--card-accent, var(--sakura-deep));
  background: var(--card-tint, var(--sakura-mist));
}

.style-swatch {
  width: 12px;
  height: 12px;
  border-radius: 999px;
  margin-top: 3px;
  flex: none;
  background: var(--card-accent, var(--sakura));
  box-shadow: 0 0 0 3px var(--card-tint, var(--sakura-pale));
}

.style-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.style-copy strong {
  font-size: 12.5px;
  color: var(--ink);
}

.style-copy small {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* 季节与光线胶囊 */
.recipe-section--inline {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.inline-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.inline-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
}

.pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.tone-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  cursor: pointer;
  transition: all 0.18s;
}

.tone-pill.is-active {
  border-color: var(--pill-accent, var(--sakura-deep));
  background: var(--pill-tint, var(--sakura-pale));
  color: var(--ink);
  font-weight: 600;
}

.pill-range {
  font-size: 10px;
  color: var(--faint);
}

/* 实时配方预览条 */
.active-recipe-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 7px 10px;
  border-radius: 12px;
  background: var(--sakura-mist);
  border: 1px dashed rgba(201, 58, 99, 0.25);
}

.recipe-bar-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--sakura-deep);
}

.recipe-chip {
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--ink);
  border: 1px solid var(--line);
}

.prompt-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.prompt-tool-hint {
  font-size: 12px;
  color: var(--faint);
}

.polish-status {
  margin: 0;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 10px;
}

.polish-status.is-error {
  color: #c23b56;
}

.polish-status.is-success {
  color: #246a50;
}

.polish-preserved {
  font-size: 12px;
  color: var(--muted);
}

.polish-preserved ul {
  margin: 6px 0 0;
  padding-left: 18px;
}

/* 尺寸卡 */
.size-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.size-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border-radius: 14px;
  border: 1.5px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  transition: all 0.2s;
}

.size-card.is-active {
  border-color: var(--sakura-deep);
  background: var(--sakura-mist);
}

.size-shape {
  border: 1.5px solid var(--sakura-deep);
  border-radius: 4px;
  flex: none;
}

.shape-square {
  width: 20px;
  height: 20px;
}

.shape-landscape {
  width: 26px;
  height: 15px;
}

.shape-portrait {
  width: 15px;
  height: 25px;
}

.size-copy {
  display: flex;
  flex-direction: column;
  text-align: left;
}

.size-copy b {
  font-size: 13px;
  color: var(--ink);
}

.size-copy small {
  font-size: 11px;
  color: var(--faint);
}

/* 实景二创 Remix 面板 */
.remix-source-card {
  display: grid;
  grid-template-columns: 156px minmax(0, 1fr);
  gap: 14px;
  padding: 12px;
  border-radius: 16px;
  background: var(--sakura-mist);
  border: 1px solid rgba(201, 58, 99, 0.2);
}

.remix-source-media {
  width: 156px;
  height: 118px;
  border-radius: 12px;
  overflow: hidden;
  background: var(--surface);
  display: flex;
  align-items: center;
  justify-content: center;
}

.remix-source-media img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.remix-source-info {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.remix-source-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.source-pill {
  font-size: 10.5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--ink);
  border: 1px solid var(--line);
  font-weight: 600;
}

.source-pill--cc {
  color: #246a50;
  background: #edf8f4;
  border-color: #bfe4d5;
}

.source-pill--vlm {
  color: var(--sakura-deep);
  background: var(--sakura-pale);
  border-color: transparent;
}

.remix-source-info h4 {
  margin: 0;
  font-size: 15px;
  color: var(--ink);
}

.remix-source-meta {
  margin: 0;
  font-size: 12px;
  color: var(--muted);
}

.remix-sa-note {
  margin: 0;
  font-size: 11.5px;
  color: #9b510f;
  background: #fff7e6;
  padding: 4px 8px;
  border-radius: 8px;
}

.remix-source-actions {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: auto;
}

.picker-search {
  display: flex;
  gap: 8px;
}

.picker-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  max-height: 280px;
  overflow-y: auto;
  padding-right: 2px;
}

.picker-skeleton {
  height: 118px;
  border-radius: 12px;
  background: var(--sakura-mist);
}

.picker-tile {
  padding: 0;
  border: 1.5px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  transition: all 0.2s;
}

.picker-tile:hover {
  border-color: var(--sakura-deep);
  transform: translateY(-1px);
}

.picker-tile img {
  width: 100%;
  height: 82px;
  object-fit: cover;
  display: block;
}

.picker-tile-meta {
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.picker-tile-meta strong {
  font-size: 11.5px;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.picker-tile-meta span {
  font-size: 10.5px;
  color: var(--faint);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.picker-empty {
  padding: 18px;
  text-align: center;
  border-radius: 14px;
  background: var(--sakura-mist);
  color: var(--muted);
  font-size: 13px;
}

.picker-empty-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--faint);
}

.remix-preset-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.remix-preset-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  text-align: left;
  padding: 10px 12px;
  border-radius: 14px;
  border: 1.5px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  transition: all 0.2s;
}

.remix-preset-card.is-active {
  border-color: var(--sakura-deep);
  background: var(--sakura-mist);
}

.remix-preset-card strong {
  font-size: 13px;
  color: var(--ink);
}

.remix-preset-card small {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.4;
}

/* 按钮区 */
.form-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 4px;
}

.generate-btn {
  width: 100%;
  height: 46px;
  border-radius: 14px;
  font-weight: 600;
  font-size: 15px;
}

.quota-note {
  margin: 0;
  font-size: 12px;
  color: var(--faint);
  text-align: center;
}

/* 右侧舞台 */
.stage-empty,
.stage-progress,
.stage-failed {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 12px;
  padding: 16px 10px;
}

.studio-sample { margin: 0; font-size: 12px; color: var(--muted); }
.studio-sample img {
  display: block;
  width: 100%;
  height: 210px;
  object-fit: contain;
  margin-bottom: 8px;
  border-radius: 12px;
}

.stage-sakura-orb {
  width: 68px;
  height: 68px;
  border-radius: 22px;
  background: linear-gradient(135deg, var(--sakura-pale), #d6e8f7);
  color: var(--sakura-deep);
  display: flex;
  align-items: center;
  justify-content: center;
}

.stage-heading {
  margin: 0;
  font-family: var(--display);
  font-size: 26px;
  font-weight: 400;
  color: var(--ink);
}

.stage-desc {
  margin: 0;
  max-width: 400px;
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--muted);
}

.quick-recipes {
  width: 100%;
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
}

.quick-recipes-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--sakura-deep);
}

.quick-recipe-btn {
  width: 100%;
  text-align: left;
  padding: 11px 14px;
  border-radius: 14px;
  border: 1px solid var(--line);
  background: var(--sakura-mist);
  cursor: pointer;
  transition: all 0.2s;
}

.quick-recipe-btn:hover:not(:disabled) {
  border-color: var(--sakura-deep);
  background: var(--sakura-pale);
  transform: translateY(-1px);
}

.qr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.qr-head strong {
  font-size: 13px;
  color: var(--ink);
}

.qr-go {
  font-size: 12px;
  color: var(--sakura-deep);
  font-weight: 600;
}

.quick-recipe-btn p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--muted);
}

.stage-retention {
  margin: 8px 0 0;
  font-size: 11.5px;
  color: var(--faint);
}

/* 加载动画 */
.petal-loader {
  display: flex;
  gap: 10px;
  margin-bottom: 6px;
}

.petal-loader span {
  width: 12px;
  height: 12px;
  border-radius: 50% 0 50% 50%;
  background: var(--sakura);
  animation: petal-pulse 1.3s ease-in-out infinite;
}

.petal-loader span:nth-child(2) {
  animation-delay: 0.2s;
  background: var(--sakura-deep);
}

.petal-loader span:nth-child(3) {
  animation-delay: 0.4s;
  background: #f09bb4;
}

.petal-loader span:nth-child(4) {
  animation-delay: 0.6s;
  background: #7ab6d8;
}

@keyframes petal-pulse {
  0%,
  100% {
    transform: translateY(0) scale(0.85) rotate(0deg);
    opacity: 0.55;
  }
  50% {
    transform: translateY(-8px) scale(1.15) rotate(35deg);
    opacity: 1;
  }
}

.progress-phase {
  margin: 0;
  font-size: 14px;
  color: var(--sakura-deep);
  font-weight: 500;
}

.progress-time {
  margin: 0;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.progress-track {
  width: 100%;
  max-width: 340px;
  height: 8px;
  border-radius: 999px;
  background: var(--sakura-mist);
  overflow: hidden;
}

.progress-bar {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--sakura), var(--sakura-deep));
  transition: width 0.8s ease;
}

.progress-prompt-preview {
  margin: 4px 0 0;
  max-width: 400px;
  font-size: 12px;
  color: var(--muted);
  background: var(--sakura-mist);
  padding: 8px 12px;
  border-radius: 12px;
  line-height: 1.5;
}

.progress-hint {
  margin: 0;
  max-width: 360px;
  font-size: 12px;
  color: var(--faint);
}

/* 成功结果舞台 */
.stage-result {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.result-figure {
  margin: 0;
  border-radius: 18px;
  overflow: hidden;
  background: var(--sakura-mist);
  border: 1px solid var(--line);
}

.result-img {
  display: block;
  width: 100%;
  max-height: 520px;
  object-fit: contain;
  background: #fdf6f8;
}

.result-img-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 320px;
  color: var(--muted);
}

.result-caption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 14px;
  background: var(--surface);
  border-top: 1px solid var(--line);
  font-size: 12px;
  color: var(--muted);
}

.result-badges {
  display: flex;
  gap: 6px;
}

.result-badge {
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--sakura-pale);
  color: var(--sakura-deep);
  font-weight: 600;
}

.result-badge--remix {
  background: #e7f6f0;
  color: #216b51;
}

.result-prompt-box {
  font-size: 12px;
  color: var(--muted);
  background: var(--sakura-mist);
  padding: 8px 12px;
  border-radius: 12px;
}

.result-prompt-box p {
  margin: 6px 0 0;
  line-height: 1.6;
}

.result-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
}

.result-note {
  margin: 0;
  font-size: 12px;
  color: var(--faint);
  text-align: center;
}

.stage-failed-icon {
  color: #d0445e;
}

.failed-msg {
  margin: 0;
  max-width: 380px;
  font-size: 13.5px;
  color: var(--muted);
}

/* 历史胶片带 */
.history {
  margin-top: clamp(28px, 4vw, 44px);
}

.history-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.history-title {
  margin: 0;
  font-family: var(--display);
  font-size: 24px;
  font-weight: 400;
  color: var(--ink);
}

.history-sub {
  font-size: 12.5px;
  color: var(--faint);
}

.history-empty {
  padding: 28px;
  text-align: center;
  border-radius: 18px;
  background: var(--surface);
  border: 1px dashed var(--line);
  color: var(--muted);
  font-size: 13.5px;
}

.history-grid {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 12px;
}

.history-skeleton {
  height: 160px;
  border-radius: 16px;
  background: var(--surface);
}

.history-item {
  position: relative;
}

.history-btn {
  width: 100%;
  padding: 0;
  border: 1.5px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
  background: var(--surface);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  text-align: left;
  transition: all 0.2s;
}

.history-btn:hover,
.history-btn.is-current {
  border-color: var(--sakura-deep);
  transform: translateY(-2px);
  box-shadow: 0 10px 22px rgba(201, 58, 99, 0.1);
}

.history-thumb {
  width: 100%;
  height: 126px;
  object-fit: cover;
  display: block;
}

.history-thumb--empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  background: var(--sakura-mist);
  color: var(--muted);
  font-size: 11px;
}

.history-remix-pill {
  position: absolute;
  top: 8px;
  left: 8px;
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(33, 107, 81, 0.9);
  color: #fff;
  font-size: 10px;
  font-weight: 600;
}

.history-tag {
  position: absolute;
  top: 8px;
  right: 32px;
}

.history-snippet {
  padding: 8px 10px;
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-del {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 22px;
  height: 22px;
  border-radius: 999px;
  border: none;
  background: rgba(74, 43, 53, 0.68);
  color: #fff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.history-del:hover {
  background: #c93a63;
}

/* 发布弹窗 */
.publish-modal {
  max-width: 560px;
  width: calc(100vw - 32px);
  border-radius: 22px;
}

.publish-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.pub-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pub-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.publish-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}

.pub-lock-hint {
  font-weight: 400;
  color: #9b510f;
}

.license-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.lic-card {
  text-align: left;
  padding: 8px 10px;
  border-radius: 12px;
  border: 1.5px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lic-card.is-active {
  border-color: var(--sakura-deep);
  background: var(--sakura-mist);
}

.lic-card:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.lic-card strong {
  font-size: 12.5px;
  color: var(--ink);
}

.lic-card small {
  font-size: 11px;
  color: var(--muted);
}

.publish-check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  color: var(--ink);
  cursor: pointer;
}

.publish-check--required {
  padding: 8px 10px;
  border-radius: 10px;
  background: #fff7e6;
  color: #7c440a;
}

.publish-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

/* 响应式 */
@media (max-width: 1020px) {
  .studio-grid {
    grid-template-columns: 1fr;
  }
  .stage-card {
    position: static;
    min-height: 360px;
  }
}

@media (max-width: 640px) {
  .landmark-grid,
  .style-grid,
  .recipe-section--inline,
  .remix-preset-grid,
  .picker-grid,
  .pub-row-2,
  .license-grid {
    grid-template-columns: 1fr;
  }
  .remix-source-card {
    grid-template-columns: 1fr;
  }
  .remix-source-media {
    width: 100%;
    height: 180px;
  }
  .size-options {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
