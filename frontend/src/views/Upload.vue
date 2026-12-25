<template>
  <div class="upload-page">
    <SiteHeader />

    <main class="upload-main">
      <div class="upload-shell">
        <nav class="upload-crumb" aria-label="面包屑">
          <button type="button" class="crumb-back" @click="handleBack">
            <svg width="15" height="15" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path d="M12.4 4.6 7 10l5.4 5.4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
            返回
          </button>
          <span class="crumb-sep" aria-hidden="true">/</span>
          <RouterLink class="crumb-link" to="/">首页</RouterLink>
          <span class="crumb-sep" aria-hidden="true">/</span>
          <span class="crumb-current">投稿</span>
        </nav>

        <div v-if="challenge && !allUploaded" class="challenge-banner">
          <label>
            <input v-model="participate" type="checkbox" :disabled="uploading" />
            本次将投稿参与主题征集 · {{ challenge }}
          </label>
          <RouterLink :to="`/challenges/${challenge}`">查看征集规则 →</RouterLink>
          <p>勾选后，成功上传的作品将自动报名。未勾选时仅提交至画廊。</p>
        </div>

        <header class="upload-hero">
          <div class="hero-copy">
            <p class="hero-eyebrow">
              <n-icon :component="SparklesOutline" :size="14" />
              投稿 · 视觉百花
            </p>
            <h1 class="hero-title">分享你的作品</h1>
            <p class="hero-lead">
              校园摄影、AI 生成图像或模板素材，都可以在这里发布。请如实填写作品信息，并完成 AI 生成声明。
            </p>
            <ul class="hero-points">
              <li>
                <n-icon :component="CheckmarkCircleOutline" :size="15" />
                最多 20 张 · 单张 ≤ 20MB
              </li>
              <li>
                <n-icon :component="CheckmarkCircleOutline" :size="15" />
                原图只读，预览不裁切
              </li>
              <li>
                <n-icon :component="CheckmarkCircleOutline" :size="15" />
                AI 生成内容依法声明并标注
              </li>
            </ul>
          </div>

          <ol class="steps" aria-label="投稿步骤">
            <li
              v-for="step in steps"
              :key="step.key"
              class="step"
              :class="`is-${step.state}`"
              :aria-current="step.state === 'active' ? 'step' : undefined"
            >
              <span class="step-no">{{ step.no }}</span>
              <span class="step-body">
                <span class="step-title">{{ step.title }}</span>
                <span class="step-note">{{ step.note }}</span>
              </span>
            </li>
          </ol>
        </header>

        <div class="upload-grid">
          <!-- ── 左：预览舞台 ─────────────────────────────── -->
          <section class="stage-col" aria-label="作品预览">
            <div class="stage-card">
              <n-upload
                ref="uploadControl"
                class="stage-upload"
                :multiple="true"
                :disabled="uploading"
                accept="image/*"
                :show-file-list="false"
                :custom-request="handleUploadRequest"
                @before-upload="handleBeforeUpload"
                @change="handleFileChange"
              >
                <n-upload-dragger class="stage-dragger">
                  <div v-if="!fileList.length" class="drop">
                    <span class="drop-icon" aria-hidden="true">
                      <n-icon :component="CloudUploadOutline" :size="30" />
                    </span>
                    <h2 class="drop-title">点击或拖拽图片到这里</h2>
                    <p class="drop-sub">支持 JPG / PNG / WebP，可一次选择多张；单张不超过 20MB</p>
                    <span class="drop-btn">选择图片</span>
                    <p class="drop-note">原图只读上传，展示时保持原始比例，不做裁切。</p>
                  </div>

                  <div v-else class="stage">
                    <div
                      class="stage-frame"
                      :style="stageFrameStyle"
                      :class="{ 'is-ready': imgLoaded }"
                    >
                      <img
                        v-if="activeItem?.preview"
                        class="stage-blur"
                        :src="activeItem.preview"
                        alt=""
                        aria-hidden="true"
                      />
                      <img
                        v-if="activeItem?.preview"
                        class="stage-img"
                        :src="activeItem.preview"
                        :alt="`预览：${activeItem.file.name}`"
                        @load="imgLoaded = true"
                      />
                      <div class="stage-badges">
                        <span class="stage-chip">{{ dimsText }}</span>
                        <span class="stage-chip">{{ sizeText }}</span>
                        <span class="stage-chip">{{ typeText }}</span>
                      </div>
                      <button
                        type="button"
                        class="stage-remove"
                        aria-label="移除当前图片"
                        :disabled="uploading"
                        @click.stop="removeActive"
                      >
                        <n-icon :component="CloseOutline" :size="16" />
                      </button>
                    </div>
                    <p class="stage-caption">
                      <span>点击预览区继续添加，或拖入更多图片（{{ fileList.length }}/20）</span>
                      <span class="stage-caption-hint">预览按原始比例显示，未裁切</span>
                    </p>
                  </div>
                </n-upload-dragger>
              </n-upload>
            </div>

            <div v-if="fileList.length" class="strip-card">
              <div class="strip-head">
                <span class="strip-title">已选作品 <strong>{{ fileList.length }}</strong> 张</span>
                <div class="strip-stats">
                  <span v-if="preflightBusyCount" class="strip-stat">预审中 {{ preflightBusyCount }}</span>
                  <span class="strip-stat">可提交 {{ uploadReadyCount }}</span>
                  <span v-if="successCount" class="strip-stat is-ok">成功 {{ successCount }}</span>
                  <span v-if="errorCount" class="strip-stat is-error">失败 {{ errorCount }}</span>
                  <button type="button" class="link-btn" :disabled="uploading" @click="clearAll">清空列表</button>
                </div>
              </div>
              <div class="strip-list">
                <button
                  v-for="(item, index) in fileList"
                  :key="item.id"
                  type="button"
                  class="strip-thumb"
                  :class="[`is-${item.status}`, { 'is-active': index === activeIndex }]"
                  :aria-label="`查看第 ${index + 1} 张预览`"
                  :aria-pressed="index === activeIndex"
                  @click="handleThumbClick(index)"
                >
                  <img v-if="item.preview" :src="item.preview" alt="" />
                  <span v-if="item.status === 'pending'" class="strip-state">{{ index + 1 }}</span>
                  <span
                    v-else-if="item.status === 'uploading'"
                    class="strip-state is-uploading"
                    :aria-label="item.progress >= 100 ? '服务器处理中' : `已传输 ${item.progress}%`"
                  >
                    {{ item.progress >= 100 ? '···' : `${item.progress}%` }}
                  </span>
                  <span v-else-if="item.status === 'success'" class="strip-state is-ok" aria-label="上传成功">
                    <n-icon :component="CheckmarkOutline" :size="14" />
                  </span>
                  <span v-else class="strip-state is-error" aria-label="上传失败">
                    <n-icon :component="CloseOutline" :size="14" />
                  </span>
                  <span
                    v-if="item.status === 'uploading'"
                    class="strip-progress"
                    :style="{ width: `${item.progress}%` }"
                    aria-hidden="true"
                  />
                </button>
              </div>
              <ul v-if="errorCount" class="file-errors" aria-label="上传失败详情">
                <li v-for="item in errorItems" :key="item.id" class="file-error-item">
                  <div class="file-error-copy">
                    <strong>{{ item.file.name }}</strong>
                    <span>{{ item.errorMsg || '上传失败，请重试' }}</span>
                  </div>
                  <button
                    type="button"
                    class="link-btn"
                    :disabled="uploading || !aigcReady || !publishConfirmed"
                    @click="retryUpload(item.index)"
                  >
                    重试
                  </button>
                </li>
              </ul>
            </div>

            <div class="tips-card">
              <h2 class="tips-title">投稿之后</h2>
              <ol class="tips-list">
                <li>
                  <span class="tips-no">1</span>
                  <div>
                    <strong>Agent 先审</strong>
                    <p>规则校验 + 视觉快筛，低风险作品免审即发；高风险或图生图 / 换脸进入 L2 人工前审。</p>
                  </div>
                </li>
                <li>
                  <span class="tips-no">2</span>
                  <div>
                    <strong>公开展示</strong>
                    <p>通过后会出现在「探索」与检索结果里，保留署名与授权信息，图片按原始比例展示。</p>
                  </div>
                </li>
                <li>
                  <span class="tips-no">3</span>
                  <div>
                    <strong>合规下载</strong>
                    <p>下载遵循作品页所示授权；AI 生成作品的原图副本会写入 XMP 隐式标识。</p>
                  </div>
                </li>
              </ol>
            </div>

            <div v-if="recentWorks.length" class="recent-card" aria-label="近期发布">
              <div class="recent-head">
                <h2 class="recent-title">近期发布</h2>
                <RouterLink to="/explore" class="recent-more">
                  去探索
                  <n-icon :component="ArrowForwardOutline" :size="13" />
                </RouterLink>
              </div>
              <p class="recent-sub">看看大家刚分享的作品，也许能给你一点灵感。</p>
              <ul class="recent-list">
                <li v-for="work in recentWorks" :key="work.id">
                  <RouterLink class="recent-item" :to="`/photo/${work.id}`">
                    <span class="recent-thumb">
                      <img :src="work.thumbUrl" :alt="work.title" loading="lazy" decoding="async" />
                    </span>
                    <span class="recent-body">
                      <span class="recent-name">{{ work.title }}</span>
                      <span class="recent-meta">
                        <span v-if="work.season" class="recent-season">{{ work.season }}</span>
                        <span class="recent-author">{{ work.author }}</span>
                      </span>
                    </span>
                  </RouterLink>
                </li>
              </ul>
            </div>

            <div v-if="uploading" class="status-card" aria-live="polite">
              <div class="status-head">
                <span class="status-title">{{ uploadStageTitle }}</span>
                <span class="status-count">{{ successCount + errorCount }} / {{ fileList.length }}</span>
              </div>
              <div
                class="status-bar"
                role="progressbar"
                :aria-valuenow="overallProgress"
                aria-valuemin="0"
                aria-valuemax="100"
                :aria-valuetext="uploadStageTitle"
              >
                <span class="status-bar-fill" :style="{ width: `${overallProgress}%` }" />
              </div>
              <p class="status-file">{{ activeUploadItem?.file.name }}</p>
              <p class="status-note">{{ uploadStageNote }}</p>
            </div>

            <div v-if="uploadHasErrors" class="error-card" role="alert">
              <div>
                <h2 class="error-title">有 {{ errorCount }} 张作品未上传</h2>
                <p class="error-note">图片、作品信息和声明均已保留。处理上方列出的原因后，可只重试失败作品。</p>
              </div>
              <n-button
                type="primary"
                :disabled="!aigcReady || !publishConfirmed"
                @click="retryFailedUploads"
              >
                重试失败作品
              </n-button>
            </div>

            <div v-if="successCount" class="done-card">
              <span class="done-icon" aria-hidden="true">
                <n-icon :component="CheckmarkCircleOutline" :size="26" />
              </span>
              <div class="done-body">
                <h2 class="done-title">{{ allUploaded ? '上传完成' : '已上传作品' }}</h2>
                <p class="done-note">成功上传 {{ successCount }} 张作品，审核通过后会出现在公共页面。</p>
                <ul class="receipt-list" aria-live="polite">
                  <li v-for="item in receipts" :key="item.id">
                    <RouterLink :to="`/photo/${item.photoId}`">{{ item.metadata.title || item.file.name }} →</RouterLink>
                    <span>{{ item.photoStatus === 'approved' ? '已发布' : item.photoStatus === 'rejected' ? '已驳回' : '审核中' }}</span>
                    <template v-if="item.challengeSlug">
                      <RouterLink :to="`/challenges/${item.challengeSlug}`">查看征集</RouterLink>
                      <span>{{ item.challengeMessage }}</span>
                      <button v-if="item.challengeState === 'failed'" class="link-btn" type="button"
                        @click="uploadStore.joinChallenge(item)">仅重试参赛</button>
                    </template>
                  </li>
                </ul>
              </div>
              <div v-if="allUploaded" class="done-actions">
                <n-button size="large" @click="clearAll">继续投稿</n-button>
                <n-button size="large" type="primary" @click="router.push('/my-submissions')">查看我的投稿</n-button>
                <n-button size="large" quaternary @click="router.push('/explore')">浏览广场</n-button>
              </div>
            </div>
          </section>

          <!-- ── 右：表单 ─────────────────────────────────── -->
          <section class="form-col" aria-label="作品信息与发布声明">
            <section class="form-card">
              <header class="card-head">
                <span class="section-badge">02</span>
                <div class="card-head-copy">
                  <h2 class="card-title">作品信息</h2>
                  <p class="card-sub">{{ activeItem ? `正在编辑：${activeItem.file.name}` : '选图后 Agent 会预填信息；也可用「应用至全部」批量设置。' }}</p>
                </div>
              </header>

              <div class="draft-bar">
                <span class="draft-status" role="status" aria-live="polite">{{ draftStatus }}</span>
                <div class="draft-actions">
                  <button
                    v-if="activeItem"
                    type="button"
                    class="link-btn"
                    @click="confirmApplyMetadataToAll"
                  >
                    应用至全部
                  </button>
                  <button type="button" class="link-btn" @click="clearDraft">清除草稿</button>
                </div>
              </div>
              <p class="draft-privacy">
                仅在本机保存标题、描述和分类；署名、AI 信息、声明、同意勾选与图片不会保存。
              </p>

              <div v-if="activeItem" class="preflight-status" aria-live="polite">
                <span>{{ preflightStatusText }}</span>
                <button
                  v-if="['failed', 'skipped'].includes(activeItem.preflightStatus)"
                  type="button"
                  class="link-btn"
                  @click="uploadStore.retryPreflight(activeIndex)"
                >
                  重试预审
                </button>
              </div>
              <div v-if="seasonConflict && !uploading" class="season-choice">
                <span>{{ seasonConflict.explanation }}</span>
                <button type="button" class="link-btn" @click="switchSeason">切换为{{ seasonConflict.name }}</button>
              </div>
              <n-alert v-if="activeRisk" type="warning" :bordered="false" class="preflight-risk">
                {{ activeRisk }}。AI 判断仅供确认，不会替你勾选声明或授权。
              </n-alert>

              <div class="field-grid">
                <label class="field">
                  <span class="field-label">标题</span>
                  <n-input
                    v-model:value="formMetadata.title"
                    maxlength="200"
                    show-count
                    placeholder="给作品起个名字（可留空，默认用文件名）"
                  />
                </label>
                <label class="field">
                  <span class="field-label">署名</span>
                  <n-input
                    v-model:value="formMetadata.author"
                    maxlength="100"
                    placeholder="作者署名（默认用昵称）"
                  />
                </label>
              </div>

              <label class="field">
                <span class="field-label">描述</span>
                <n-input
                  v-model:value="formMetadata.description"
                  type="textarea"
                  :rows="3"
                  maxlength="500"
                  show-count
                  placeholder="补充拍摄地点、故事或创作说明（可留空）"
                />
              </label>

              <label class="field" v-if="activeItem">
                <span class="field-label">标签</span>
                <n-dynamic-tags v-model:value="activeTags" :max="10" />
                <span class="field-hint">Agent 会给出标签建议；回车添加，最多 10 个，可直接删除。</span>
              </label>

              <n-collapse v-if="taxonomyMetadataFields.length" ghost class="legacy-collapse">
                <n-collapse-item :title="`更多分类（已填 ${classificationCount} 项）`" name="classifications">
                  <div class="field-grid">
                    <label
                      v-for="field in taxonomyMetadataFields"
                      :key="field.key"
                      class="field"
                    >
                      <span class="field-label">{{ field.label }}</span>
                      <n-select
                        v-model:value="formMetadata.classifications[field.key]"
                        :options="classificationOptions(field.key)"
                        :multiple="isMultipleFacet(field.key)"
                        clearable
                        filterable
                        :placeholder="`当前图片的${field.label}`"
                      />
                    </label>
                  </div>
                </n-collapse-item>
              </n-collapse>

              <div class="license-picker-block">
                <span class="field-label">开源授权协议</span>
                <p class="field-hint">推荐使用 CC-BY 4.0（署名即可免费分享、二次创作）；涉商业保留可选择 CC-BY-NC 或保留所有权利。</p>
                <div class="license-choices" role="radiogroup" aria-label="开源授权协议">
                  <button
                    v-for="opt in LICENSE_OPTIONS"
                    :key="opt.code"
                    type="button"
                    class="license-choice-btn"
                    :class="{ 'is-active': uploadStore.license === opt.code }"
                    :aria-pressed="uploadStore.license === opt.code"
                    @click="uploadStore.license = opt.code"
                  >
                    <strong>{{ opt.label }}</strong>
                    <small>{{ opt.summary }}</small>
                  </button>
                </div>
              </div>
            </section>

            <section class="form-card aigc-card">
              <header class="card-head">
                <span class="section-badge">03</span>
                <div class="card-head-copy">
                  <h2 class="card-title">
                    发布声明
                    <span class="legal-tag">法定要求</span>
                  </h2>
                  <p class="card-sub">《人工智能生成合成内容标识办法》要求投稿时声明是否包含 AI 生成合成内容。</p>
                </div>
              </header>

              <n-alert type="default" :bordered="false" :show-icon="false" class="aigc-legal">
                <p>
                  请如实选择。选「是」后会展示「AI 生成」角标，下载副本会写入 XMP 标识；
                  图生图 / 换脸须取得被摄者书面同意并人工前审。详见
                  <RouterLink class="legal-link" :to="{ path: '/terms', hash: '#aigc' }" target="_blank">AI 内容规则</RouterLink>
                  与
                  <RouterLink class="legal-link" :to="{ path: '/privacy', hash: '#portrait' }" target="_blank">肖像隐私说明</RouterLink>。
                </p>
              </n-alert>

              <fieldset class="aigc-choices">
                <legend class="field-label">是否包含 AI 生成合成内容？<span class="required-mark">必选</span></legend>
                <label class="aigc-choice" :class="{ 'is-checked': aigc.declared === false }">
                  <input
                    class="aigc-input"
                    type="radio"
                    name="aigc-declared"
                    :checked="aigc.declared === false"
                    @change="setAigcDeclared(false)"
                  />
                  <span class="choice-mark" aria-hidden="true">
                    <n-icon v-if="aigc.declared === false" :component="CheckmarkOutline" :size="13" />
                  </span>
                  <span class="choice-body">
                    <strong>否</strong>
                    <small>这是我的原创拍摄 / 设计作品，不含 AI 生成内容</small>
                  </span>
                </label>
                <label class="aigc-choice" :class="{ 'is-checked': aigc.declared === true }">
                  <input
                    class="aigc-input"
                    type="radio"
                    name="aigc-declared"
                    :checked="aigc.declared === true"
                    @change="setAigcDeclared(true)"
                  />
                  <span class="choice-mark" aria-hidden="true">
                    <n-icon v-if="aigc.declared === true" :component="CheckmarkOutline" :size="13" />
                  </span>
                  <span class="choice-body">
                    <strong>是</strong>
                    <small>包含 AI 生成合成内容（AI 绘图、图生图、换脸等）</small>
                  </span>
                </label>
              </fieldset>

              <p v-if="aigc.declared === null" class="field-error">
                请先选择「是 / 否」，否则无法开始上传。
              </p>

              <template v-if="aigc.declared === true">
                <div class="field-grid">
                  <label class="field">
                    <span class="field-label">生成模型</span>
                    <n-input
                      v-model:value="aigc.model"
                      maxlength="100"
                      show-count
                      placeholder="如 qwen-image-3.0-pro / Midjourney v6"
                    />
                  </label>
                  <label class="field">
                    <span class="field-label">服务提供方</span>
                    <n-input
                      v-model:value="aigc.provider"
                      maxlength="100"
                      show-count
                      placeholder="如 阿里云百炼 / OpenAI / 本地部署"
                    />
                  </label>
                </div>

                <label class="field">
                  <span class="field-label">生成提示词</span>
                  <n-input
                    v-model:value="aigc.prompt"
                    type="textarea"
                    :rows="3"
                    maxlength="2000"
                    show-count
                    placeholder="用于生成该作品的提示词（可留空）"
                  />
                </label>

                <div class="switch-row">
                  <div class="switch-copy">
                    <span class="switch-title">公开提示词</span>
                    <p class="switch-hint">开启后提示词会展示在作品详情页，便于他人学习与复现；关闭则仅审核员可见。</p>
                  </div>
                  <n-switch v-model:value="aigc.promptPublic" aria-label="公开提示词" />
                </div>

                <label class="field">
                  <span class="field-label">图生图 / 源作品 ID</span>
                  <n-input
                    v-model:value="aigc.sourceWorkId"
                    maxlength="36"
                    placeholder="源作品 ID（作品详情页 URL 末尾），仅图生图时填写"
                  />
                  <span class="field-hint">填写后该作品进入 L2 人工前审，并必须确认已获得被摄者书面同意。</span>
                </label>

                <div class="switch-row">
                  <div class="switch-copy">
                    <span class="switch-title">换脸 / 人脸替换</span>
                    <p class="switch-hint">换脸 / 人脸替换类内容仅在获得被摄者书面同意后可发布，并强制人工前审（L2）。</p>
                  </div>
                  <n-switch v-model:value="aigc.faceSwap" aria-label="换脸 / 人脸替换" />
                </div>

                <label v-if="aigcConsentRequired" class="consent-row" :class="{ 'is-error': !aigc.consentConfirmed }">
                  <n-checkbox v-model:checked="aigc.consentConfirmed">
                    我确认已获得被摄者书面同意，可发布该图生图 / 换脸内容
                  </n-checkbox>
                  <RouterLink
                    class="legal-link consent-link"
                    :to="{ path: '/terms', hash: '#aigc' }"
                    target="_blank"
                    @click.stop
                  >
                    查看书面同意与人工前审要求
                  </RouterLink>
                  <span v-if="!aigc.consentConfirmed" class="field-error">
                    图生图 / 换脸类必须勾选此项，否则后端会拒绝上传。
                  </span>
                </label>

                <p class="aigc-summary">
                  提交后 Agent 会复核该声明；图生图 / 换脸类作品将进入 L2 人工前审后发布。
                </p>
              </template>
            </section>

            <section v-if="fileList.length && !allUploaded" class="submit-card">
              <div class="submit-info">
                <span class="submit-count">
                  可提交 <strong>{{ uploadReadyCount }}</strong> / {{ fileList.length }} 张
                  <template v-if="preflightBusyCount"> · 预审中 {{ preflightBusyCount }}</template>
                </span>
                <span class="submit-size">共 {{ totalSizeText }}</span>
              </div>
              <p class="license-summary">
                著作权仍归你；你免费、非独占授权本站用于展示、分享、预览与缓存。含可识别人物时，须已取得被摄者同意。详见
                <RouterLink class="legal-link" :to="{ path: '/terms', hash: '#content-license' }" target="_blank">服务条款</RouterLink>
                与
                <RouterLink class="legal-link" :to="{ path: '/privacy', hash: '#portrait' }" target="_blank">隐私政策</RouterLink>。
              </p>
              <div class="publish-confirm">
                <n-checkbox v-model:checked="publishConfirmed">
                  我确认有权发布这些作品；涉及人像时已取得被摄者同意，并同意上述授权（必选）
                </n-checkbox>
              </div>
              <p v-if="preflightBusyCount" class="submit-hint">
                <n-icon :component="SparklesOutline" :size="14" />
                <span>
                  还有 {{ preflightBusyCount }} 张正在预审。
                  <button type="button" class="link-btn" @click="uploadStore.skipPendingPreflights">
                    跳过等待并保留当前填写
                  </button>
                </span>
              </p>
              <p v-else-if="!aigcReady" class="submit-hint">
                <n-icon :component="AlertCircleOutline" :size="14" />
                <span>
                  请先完成 AI 生成声明{{ aigcConsentRequired && !aigc.consentConfirmed ? '，并确认已获得被摄者同意' : '' }}
                </span>
              </p>
              <p v-else-if="!publishConfirmed" class="submit-hint">
                <n-icon :component="AlertCircleOutline" :size="14" />
                <span>请先确认作品授权与肖像声明</span>
              </p>
              <div class="submit-actions">
                <n-button size="large" quaternary :disabled="uploading || !fileList.length" @click="clearAll">
                  清空
                </n-button>
                <n-button
                  type="primary"
                  size="large"
                  class="submit-btn"
                  :loading="uploading"
                  :disabled="!canSubmit"
                  @click="submitUpload"
                >
                  <template #icon>
                    <n-icon :component="CloudUploadOutline" />
                  </template>
                  {{ submitButtonText }}
                </n-button>
              </div>
              <p class="submit-tip">
                上传过程中请勿刷新；失败后输入不会清空，已成功作品不会重复提交。
              </p>
            </section>
          </section>
        </div>
      </div>
    </main>

    <SiteFooter />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage, type UploadCustomRequestOptions, type UploadInst, type UploadSettledFileInfo } from 'naive-ui'
import { storeToRefs } from 'pinia'
import {
  AlertCircleOutline,
  ArrowForwardOutline,
  CheckmarkCircleOutline,
  CheckmarkOutline,
  CloseOutline,
  CloudUploadOutline,
  SparklesOutline,
} from '@vicons/ionicons5'
import SiteHeader from '../components/layout/SiteHeader.vue'
import SiteFooter from '../components/layout/SiteFooter.vue'
import { useUploadStore, type FileItem } from '../stores/upload'
import { useAuthStore } from '../stores/auth'
import { fetchPublicPhotos, type PublicPhoto } from '../api/public'
import { getPublicTaxonomy, type TaxonomyFacet } from '../api/taxonomy'
import { FACET_LABELS, flattenTaxonomyOptions, sanitizeTaxonomySelection } from '../utils/taxonomy'
import type { PhotoMetadataForm } from '../utils/uploadMetadata'

const route = useRoute()
const router = useRouter()
const challenge = computed(() => {
  const slug = route.query.challenge
  return typeof slug === 'string' && /^[a-z0-9_-]{1,80}$/.test(slug) ? slug : ''
})
const participate = ref(false)
watch(challenge, () => { participate.value = false })
const submissionTarget = computed(() => participate.value && challenge.value ? challenge.value : undefined)
const message = useMessage()
const uploadStore = useUploadStore()
const authStore = useAuthStore()
const {
  fileList,
  uploading,
  metadata,
  aigc,
  aigcReady,
  aigcConsentRequired,
  pendingCount,
  successCount,
  errorCount,
  preflightBusyCount,
  uploadReadyCount,
} = storeToRefs(uploadStore)

const receipts = computed(() => fileList.value.filter(item => item.status === 'success' && item.photoId))
const publishConfirmed = ref(false)
const uploadControl = ref<UploadInst | null>(null)
const taxonomyFacets = ref<TaxonomyFacet[]>([])

/**
 * 近期发布：给左列底部补一张紧凑卡，避免桌面右侧长表单旁出现大面积空白。
 * 拉取失败或没有数据时整卡不渲染（不显示空态/报错）。
 */
const recentWorks = ref<PublicPhoto[]>([])

async function loadRecentWorks() {
  try {
    const page = await fetchPublicPhotos({ limit: 4, sort_by: 'published_at', sort_order: 'desc' })
    recentWorks.value = page.items.slice(0, 4)
  } catch {
    recentWorks.value = []
  }
}

const LICENSE_OPTIONS = [
  { code: 'CC-BY-4.0', label: 'CC BY 4.0（推荐）', summary: '署名即可共享与二创' },
  { code: 'CC0', label: 'CC0 公共领域', summary: '完全开放，无需署名' },
  { code: 'CC-BY-SA-4.0', label: 'CC BY-SA 4.0', summary: '署名且二创须沿用同协议' },
  { code: 'BUCT-NC', label: 'CC BY-NC 4.0', summary: '署名且限非商业用途' },
  { code: 'ARR', label: '保留所有权利', summary: '仅限站内展示，禁止未经许可转载' },
] as const

const taxonomyMetadataKeys = [
  'gallery_series',
  'source_type',
  'campus',
  'photo_type',
  'building',
  'facility',
  'landscape',
  'season',
  'animal',
  'plant',
] as const

const taxonomyMetadataFields = computed(() =>
  taxonomyMetadataKeys
    .filter((key) => classificationOptions(key).length)
    .map((key) => ({ key, label: FACET_LABELS[key] || key })),
)

interface UploadDraft {
  version: 1
  savedAt: string
  title: string
  description: string
  season: string | null
  category: string | null
  campus: string | null
  classifications: Record<string, number | number[]>
}

const draftStatus = ref('填写后自动保存到本机')
const draftStorageKey = computed(() =>
  authStore.user?.id ? `sakura.upload-draft.v1.${authStore.user.id}` : '',
)
let draftTimer: ReturnType<typeof setTimeout> | undefined
let draftReady = false
let draftSuspended = false

function currentDraft(): UploadDraft {
  return {
    version: 1,
    savedAt: new Date().toISOString(),
    title: formMetadata.value.title ?? '',
    description: formMetadata.value.description ?? '',
    season: formMetadata.value.season,
    category: formMetadata.value.category,
    campus: formMetadata.value.campus,
    classifications: { ...formMetadata.value.classifications },
  }
}

function draftHasContent(draft: UploadDraft) {
  return Boolean(
    draft.title.trim()
    || draft.description.trim()
    || draft.season
    || draft.category
    || draft.campus
    || Object.keys(draft.classifications).length,
  )
}

function removeDraftStorage() {
  if (!draftStorageKey.value) return
  try {
    localStorage.removeItem(draftStorageKey.value)
  } catch {
    draftStatus.value = '无法清除本机草稿，请检查浏览器存储权限'
  }
}

function saveDraft() {
  if (!draftReady || draftSuspended || !draftStorageKey.value) return
  const draft = currentDraft()
  if (!draftHasContent(draft)) {
    removeDraftStorage()
    draftStatus.value = '填写后自动保存到本机'
    return
  }
  try {
    localStorage.setItem(draftStorageKey.value, JSON.stringify(draft))
    const time = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    draftStatus.value = `草稿已保存 · ${time}`
  } catch {
    draftStatus.value = '本机存储不可用；内容仍保留在当前页面'
  }
}

function scheduleDraftSave() {
  if (!draftReady || draftSuspended) return
  if (draftTimer) clearTimeout(draftTimer)
  draftStatus.value = '正在保存草稿…'
  draftTimer = setTimeout(saveDraft, 400)
}

function replaceFormMetadata(value: PhotoMetadataForm) {
  if (activeItem.value) activeItem.value.metadata = value
  else metadata.value = value
}

function restoreDraft() {
  draftReady = false
  if (!draftStorageKey.value) {
    draftReady = true
    return
  }
  try {
    const raw = localStorage.getItem(draftStorageKey.value)
    if (!raw) return
    const draft = JSON.parse(raw) as Partial<UploadDraft>
    if (draft.version !== 1 || typeof draft.title !== 'string' || typeof draft.description !== 'string') {
      throw new Error('invalid draft')
    }
    const classifications: Record<string, number | number[]> = {}
    Object.entries(draft.classifications ?? {}).forEach(([key, value]) => {
      if (typeof value === 'number' && Number.isFinite(value)) {
        classifications[key] = value
      } else if (Array.isArray(value)) {
        const ids = value.filter((id): id is number => typeof id === 'number' && Number.isFinite(id))
        if (ids.length) classifications[key] = ids
      }
    })
    draftSuspended = true
    replaceFormMetadata({
      ...formMetadata.value,
      title: draft.title.slice(0, 200) || null,
      description: draft.description.slice(0, 500) || null,
      season: typeof draft.season === 'string' ? draft.season : null,
      category: typeof draft.category === 'string' ? draft.category : null,
      campus: typeof draft.campus === 'string' ? draft.campus : null,
      classifications,
    })
    draftStatus.value = '已恢复本机草稿'
    queueMicrotask(() => {
      draftSuspended = false
    })
  } catch {
    removeDraftStorage()
    draftStatus.value = '本机草稿无法读取，已清除损坏数据'
  } finally {
    draftReady = true
  }
}

function clearDraft() {
  draftSuspended = true
  if (draftTimer) clearTimeout(draftTimer)
  removeDraftStorage()
  replaceFormMetadata({
    ...formMetadata.value,
    title: null,
    description: null,
    season: null,
    category: null,
    campus: null,
    classifications: {},
  })
  draftStatus.value = '草稿已清除'
  queueMicrotask(() => {
    draftSuspended = false
  })
}

watch(draftStorageKey, (key, previousKey) => {
  if (key && key !== previousKey) restoreDraft()
})

// ── 步骤引导 ────────────────────────────────────────────
const steps = computed(() => {
  const hasFiles = fileList.value.length > 0
  return [
    {
      no: '01',
      key: 'pick',
      title: '选择作品',
      note: hasFiles ? `已选 ${fileList.value.length} 张` : '拖拽或点击选择图片',
      state: hasFiles ? 'done' : 'active',
    },
    {
      no: '02',
      key: 'info',
      title: '作品信息',
      note: hasFiles ? '标题、描述与分类' : '选择作品后填写',
      state: !hasFiles ? 'todo' : 'active',
    },
    {
      no: '03',
      key: 'declare',
      title: '发布声明',
      note:
        aigc.value.declared === null
          ? 'AI 生成声明（必选）'
          : aigcReady.value && publishConfirmed.value
            ? '声明已完成'
            : '请补全声明与授权',
      state: !hasFiles ? 'todo' : aigcReady.value && publishConfirmed.value ? 'done' : 'active',
    },
  ]
})

// ── 预览舞台 ────────────────────────────────────────────
const activeIndex = ref(0)
const imgLoaded = ref(false)

const activeItem = computed<FileItem | null>(() => {
  return fileList.value[activeIndex.value] ?? fileList.value[0] ?? null
})

const formMetadata = computed<PhotoMetadataForm>(() =>
  activeItem.value?.metadata ?? metadata.value,
)
const classificationCount = computed(() =>
  Object.values(formMetadata.value.classifications).filter(value =>
    Array.isArray(value) ? value.length > 0 : value != null,
  ).length,
)
const activeTags = computed<string[]>({
  get: () => activeItem.value?.tags ?? [],
  set: (tags) => {
    if (activeItem.value) activeItem.value.tags = tags
  },
})
const preflightStatusText = computed(() => {
  switch (activeItem.value?.preflightStatus) {
    case 'queued': return '等待 AI 预审'
    case 'running': return 'Agent 正在看图并填写信息…'
    case 'completed': return 'AI 建议已填入，请逐项确认'
    case 'failed': return activeItem.value?.preflightError || '预审失败，可手工填写或重试'
    case 'skipped': return '已跳过预审，将使用当前填写的信息'
    default: return ''
  }
})
const seasonNames = ['春季', '夏季', '秋季', '冬季']
function seasonName(raw?: string | null) {
  if (!raw) return ''
  const index = ['spring', 'summer', 'autumn', 'winter'].indexOf(raw.toLowerCase())
  return seasonNames[index] || seasonNames.find(name => raw === name || raw === name[0]) || ''
}

const confirmedSeasons = ref(new WeakSet<FileItem>())
const seasonConflict = computed(() => {
  const item = activeItem.value
  if (!item || confirmedSeasons.value.has(item) || !['pending', 'error'].includes(item.status) || item.preflightStatus !== 'completed') return
  const suggested = seasonName(item.preflightResponse?.suggestions?.facets?.season)
  if (!suggested) return
  const options = classificationOptions('season')
  const selection = item.metadata.classifications.season
  const selected = options.find(o => o.value === (Array.isArray(selection) ? selection[0] : selection))
  const current = seasonName(selected?.node.name || item.metadata.season)
  if (current && current !== suggested) {
    return { explanation: `当前为${current}，预审建议${suggested}。`, name: suggested }
  }
  // 文件修改时间仅作弱提示，可能是导出日期，绝不据此自动改变投稿信息。
  if (!item.file.lastModified) return
  const month = new Date(item.file.lastModified).getMonth()
  const local = seasonNames[Math.floor(((month + 10) % 12) / 3)]
  if (local && local !== suggested) {
    return { explanation: `预审建议${suggested}，文件修改时间在${local}，请按实际拍摄季节确认。`, name: local }
  }
})

function switchSeason() {
  const name = seasonConflict.value?.name
  if (!name || uploading.value || !activeItem.value) return
  confirmedSeasons.value.add(activeItem.value)
  const option = classificationOptions('season').find(o => !o.disabled && seasonName(o.node.name) === name)
  if (option) formMetadata.value.classifications.season = isMultipleFacet('season') ? [option.value] : option.value
  formMetadata.value.season = option ? null : name
}

const activeRisk = computed(() => {
  const suggestions = activeItem.value?.preflightResponse?.suggestions
  if (!suggestions) return ''
  const risks = []
  if (suggestions.has_identifiable_person) risks.push('含可识别人像，发布后将进入人像分层')
  if (suggestions.likely_aigc) risks.push('疑似 AI 生成，请核对下方的作者声明')
  if (suggestions.sensitive_content || suggestions.suggested_tier === 'L2') risks.push('需要人工预审')
  if (suggestions.copyright_risk === 'high' || suggestions.copyright_risk === 'medium') risks.push('存在版权确认事项')
  return risks.join('；')
})

watch(formMetadata, scheduleDraftSave, { deep: true })

watch(
  () => fileList.value.length,
  (length) => {
    if (!length) activeIndex.value = 0
    else if (activeIndex.value >= length) activeIndex.value = length - 1
  },
)

watch(activeItem, () => {
  imgLoaded.value = false
})

const stageFrameStyle = computed(() => {
  const item = activeItem.value
  if (item?.width && item?.height) {
    return { aspectRatio: `${item.width} / ${item.height}` }
  }
  return { aspectRatio: '4 / 3' }
})

const dimsText = computed(() => {
  const item = activeItem.value
  if (!item) return '—'
  if (item.width && item.height) return `${item.width} × ${item.height}`
  return '读取尺寸中…'
})

const sizeText = computed(() => (activeItem.value ? formatFileSize(activeItem.value.file.size) : ''))

const typeText = computed(() => {
  const name = activeItem.value?.file.name ?? ''
  const ext = name.includes('.') ? name.slice(name.lastIndexOf('.') + 1) : ''
  return ext ? ext.toUpperCase() : '图片'
})

const totalSizeText = computed(() => {
  const total = fileList.value.reduce((sum, item) => sum + item.file.size, 0)
  return formatFileSize(total)
})

const overallProgress = computed(() => {
  const totalBytes = fileList.value.reduce((sum, item) => sum + item.file.size, 0)
  if (!totalBytes) return 0
  const loadedBytes = fileList.value.reduce((sum, item) => {
    if (item.status === 'success') return sum + item.file.size
    if (item.status === 'uploading') return sum + item.file.size * item.progress / 100
    return sum
  }, 0)
  return Math.min(100, Math.round(loadedBytes * 100 / totalBytes))
})

const activeUploadItem = computed(() => fileList.value.find(item => item.status === 'uploading') ?? null)
const activeUploadPosition = computed(() => {
  const index = fileList.value.findIndex(item => item.status === 'uploading')
  return index >= 0 ? index + 1 : 0
})
const uploadStageTitle = computed(() => {
  const item = activeUploadItem.value
  if (!item) return '正在准备上传'
  if (item.progress >= 100) return `第 ${activeUploadPosition.value} 张已发送，服务器处理中`
  return `正在传输第 ${activeUploadPosition.value} 张 · ${item.progress}%`
})
const uploadStageNote = computed(() => {
  const item = activeUploadItem.value
  if (!item) return '正在准备上传请求，请保持页面打开。'
  if (item.progress >= 100) {
    return '服务器正在解码、生成预览并写入存储；收到成功响应后才会开始下一张。'
  }
  const loaded = formatFileSize(item.file.size * item.progress / 100)
  return `已发送 ${loaded} / ${formatFileSize(item.file.size)}。请勿刷新；切换缩略图可逐图修改，「应用至全部」用于批量设置。`
})

const allUploaded = computed(() => {
  return (
    fileList.value.length > 0 &&
    pendingCount.value === 0 &&
    errorCount.value === 0 &&
    !uploading.value &&
    successCount.value === fileList.value.length
  )
})
const uploadHasErrors = computed(() => !uploading.value && errorCount.value > 0)
const errorItems = computed(() =>
  fileList.value
    .map((item, index) => ({ ...item, index }))
    .filter(item => item.status === 'error'),
)
const canSubmit = computed(() =>
  (uploadReadyCount.value > 0)
  && !uploading.value
  && aigcReady.value
  && publishConfirmed.value,
)
const submitButtonText = computed(() => {
  if (uploading.value) return '正在上传…'
  if (uploadReadyCount.value) return `上传可提交作品 (${uploadReadyCount.value}/${fileList.value.length})`
  if (preflightBusyCount.value) return `等待预审 (${preflightBusyCount.value})`
  if (pendingCount.value) return `开始上传 (${pendingCount.value}/${fileList.value.length})`
  return `重试失败 (${errorCount.value})`
})

watch(allUploaded, uploaded => {
  if (!uploaded) return
  if (draftTimer) clearTimeout(draftTimer)
  removeDraftStorage()
  draftStatus.value = '本次投稿已完成，草稿已清除'
})

function setAigcDeclared(value: boolean) {
  aigc.value.declared = value
}

function removeActive() {
  removeFile(activeIndex.value)
}

function handleThumbClick(index: number) {
  activeIndex.value = index
}

// ── 文件选择与上传 ──────────────────────────────────────
function handleBack() {
  if (router.options.history.state.back === '/my-submissions') {
    router.back()
  } else {
    router.push('/')
  }
}

function handleBeforeUpload(options: { file: UploadSettledFileInfo }) {
  const file = options.file.file
  if (!file) {
    message.error(`${options.file.name} 无法读取，请重新选择`)
    return false
  }

  if (!file.type.startsWith('image/')) {
    message.error(`${file.name} 不是图片文件`)
    return false
  }

  if (file.size > 20 * 1024 * 1024) {
    message.error(`${file.name} 为 ${formatFileSize(file.size)}，超过单张 20MB 限制`)
    return false
  }

  return true
}

function handleFileChange() {
  // 文件由 custom-request 统一收进 store，此处无需额外处理
}

function handleUploadRequest(options: UploadCustomRequestOptions) {
  const file = options.file.file
  if (!file) {
    options.onError()
    return
  }
  if (fileList.value.length >= 20) {
    message.error(`最多选择 20 张，已跳过 ${file.name}`)
    options.onFinish()
    return
  }
  const duplicate = fileList.value.some(item =>
    item.file.name === file.name
    && item.file.size === file.size
    && item.file.lastModified === file.lastModified,
  )
  if (duplicate) {
    message.warning(`已跳过重复图片：${file.name}`)
    options.onFinish()
    return
  }
  uploadStore.addFiles([file])
  options.onFinish()
}

function removeFile(index: number) {
  if (uploading.value) return
  uploadStore.removeFile(index)
  uploadControl.value?.clear()
}

function confirmApplyMetadataToAll() {
  const count = fileList.value.filter(item => ['pending', 'error'].includes(item.status)).length
  if (!count) return
  if (window.confirm(`将当前标题、描述、标签和分类应用到 ${count} 张未上传作品，覆盖这些图片的对应信息。确定继续吗？`)) {
    uploadStore.applyMetadataToAll(formMetadata.value, activeTags.value)
  }
}

function clearAll() {
  if (uploading.value) return
  clearDraft()
  uploadStore.clearAll()
  uploadControl.value?.clear()
  publishConfirmed.value = false
  activeIndex.value = 0
}

function sanitizeMetadata() {
  if (taxonomyFacets.value.length) {
    formMetadata.value.classifications = sanitizeTaxonomySelection(
      taxonomyFacets.value,
      formMetadata.value.classifications,
    )
  }
}

async function startUpload() {
  if (!canSubmit.value) return
  sanitizeMetadata()
  await uploadStore.startUpload(message, submissionTarget.value)
}

async function retryFailedUploads() {
  if (!canSubmit.value) return
  sanitizeMetadata()
  await uploadStore.retryFailedUploads(message, submissionTarget.value)
}

async function submitUpload() {
  if (pendingCount.value) await startUpload()
  else await retryFailedUploads()
}

async function retryUpload(index: number) {
  if (!canSubmit.value || uploading.value) return
  sanitizeMetadata()
  await uploadStore.retryUpload(index, message, submissionTarget.value)
}

function handleBeforeUnload(event: BeforeUnloadEvent) {
  const hasUnfinishedFiles = fileList.value.some(item => item.status !== 'success')
  if (!uploading.value && !hasUnfinishedFiles) return
  event.preventDefault()
  event.returnValue = ''
}

// ── 分类数据 ────────────────────────────────────────────
function facetByKey(facetKey: string) {
  return taxonomyFacets.value.find((facet) => facet.key === facetKey)
}

function classificationOptions(facetKey: string) {
  const facet = facetByKey(facetKey)
  return facet ? flattenTaxonomyOptions(facet.nodes, (node) => node.id) : []
}

function isMultipleFacet(facetKey: string) {
  return facetByKey(facetKey)?.selection_mode === 'multiple'
}

function formatFileSize(bytes: number): string {
  const units = ['B', 'KB', 'MB', 'GB']
  let size = bytes
  let unitIndex = 0
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024
    unitIndex++
  }
  return `${size.toFixed(2)} ${units[unitIndex]}`
}

onMounted(async () => {
  restoreDraft()
  window.addEventListener('beforeunload', handleBeforeUnload)
  void loadRecentWorks()
  try {
    taxonomyFacets.value = await getPublicTaxonomy()
    uploadStore.setTaxonomyFacets(taxonomyFacets.value)
  } catch (error) {
    console.error('加载分类失败:', error)
  }
})

onBeforeUnmount(() => {
  uploadStore.dispose()
  if (draftTimer) clearTimeout(draftTimer)
  window.removeEventListener('beforeunload', handleBeforeUnload)
})
</script>

<style scoped>
.challenge-banner, .season-choice {
  padding: 14px 18px;
  background: var(--sakura-mist);
  border: 1px solid var(--line);
  border-radius: 16px;
  font-size: var(--fs-sm);
  margin-block: 12px;
}
.challenge-banner a, .receipt-list a, .season-choice button { color: var(--sakura-deep); }
.challenge-banner label, .season-choice span { margin-right: 10px; }
.receipt-list { padding: 0; margin-top: 12px; font-size: var(--fs-sm); }
.receipt-list li {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding-block: 8px;
  border-top: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.upload-page {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  background: var(--ground);
}

.upload-main {
  flex: 1 0 auto;
  padding: 20px 0 72px;
  background:
    radial-gradient(60em 26em at 8% -4%, rgba(232, 98, 140, 0.07) 0%, transparent 62%),
    radial-gradient(46em 22em at 96% 6%, rgba(214, 232, 247, 0.42) 0%, transparent 58%);
}

.upload-shell {
  width: min(var(--maxw, 1320px), 100%);
  margin: 0 auto;
  padding: 0 var(--margin, 24px);
}

.upload-crumb {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0 6px;
  color: var(--faint);
  font-size: var(--fs-xs);
}

.crumb-back {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 10px 4px 6px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  background: var(--surface);
  color: var(--muted);
  font-size: var(--fs-xs);
  cursor: pointer;
  transition: color var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out);
}

.crumb-back:hover {
  color: var(--sakura-deep);
  border-color: var(--sakura);
}

.crumb-sep {
  opacity: 0.6;
}

.crumb-link {
  color: var(--muted);
  text-decoration: none;
}

.crumb-link:hover {
  color: var(--sakura-deep);
}

.crumb-current {
  color: var(--ink);
}

/* ── Hero ─────────────────────────────────────────────── */
.upload-hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 32px;
  align-items: start;
  margin: 18px 0 26px;
}

.hero-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--sakura-deep);
  font-size: 12px;
  letter-spacing: 0.16em;
}

.hero-title {
  margin: 12px 0 0;
  color: var(--ink);
  font-family: var(--display);
  font-size: clamp(44px, 5vw, 60px);
  font-weight: 400;
  line-height: 1.1;
  letter-spacing: 0.02em;
}

.hero-lead {
  max-width: var(--measure-lead, 21em);
  margin: 14px 0 0;
  color: var(--muted);
  font-size: clamp(16px, 1.35vw, 20px);
  line-height: var(--lh-lead, 1.85);
}

.hero-points {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin: 18px 0 0;
  padding: 0;
  list-style: none;
}

.hero-points li {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--muted);
  font-size: var(--fs-sm);
}

.hero-points :deep(.n-icon) {
  color: var(--sakura-deep);
}

.steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.step {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-md, 14px);
  background: var(--surface);
  transition: border-color var(--dur) var(--ease-out), background-color var(--dur) var(--ease-out);
}

.step.is-active {
  border-color: var(--sakura);
  background: var(--sakura-wash);
}

.step.is-done {
  border-color: transparent;
  background: var(--surface-soft);
}

.step-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--surface-soft);
  color: var(--muted);
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.step.is-active .step-no {
  background: var(--sakura-deep);
  color: var(--on-accent);
}

.step.is-done .step-no {
  background: var(--sakura-pale);
  color: var(--sakura-deep);
}

.step-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.step-title {
  color: var(--ink);
  font-size: var(--fs-sm);
  font-weight: 600;
}

.step-note {
  color: var(--faint);
  font-size: 11.5px;
}

/* ── 两栏 ─────────────────────────────────────────────── */
.upload-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) 440px;
  gap: 24px;
  align-items: start;
}

.stage-col,
.form-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

/* ── 舞台 ─────────────────────────────────────────────── */
.stage-card {
  padding: 12px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.stage-upload {
  display: block;
  width: 100%;
}

.stage-upload :deep(.n-upload-dragger) {
  padding: 0;
  border: 2px dashed var(--line-strong);
  border-radius: calc(var(--r-card) - 6px);
  background: var(--surface-soft);
  transition: border-color var(--dur) var(--ease-out), background-color var(--dur) var(--ease-out);
}

.stage-upload :deep(.n-upload-dragger:hover),
.stage-upload :deep(.n-upload--drag-over .n-upload-dragger) {
  border-color: var(--sakura);
  background: var(--sakura-wash);
}

.drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 62px 24px 54px;
  text-align: center;
}

.drop-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 66px;
  height: 66px;
  border-radius: 50%;
  background: var(--sakura-pale);
  color: var(--sakura-deep);
}

.drop-title {
  margin: 6px 0 0;
  color: var(--ink);
  font-size: var(--fs-16);
  font-weight: 600;
}

.drop-sub {
  margin: 0;
  color: var(--muted);
  font-size: var(--fs-sm);
  line-height: 1.7;
}

.drop-btn {
  display: inline-flex;
  align-items: center;
  height: 40px;
  margin-top: 6px;
  padding: 0 22px;
  border-radius: var(--r-pill);
  background: var(--sakura-deep);
  color: var(--on-accent);
  font-size: var(--fs-sm);
  font-weight: 500;
  transition: background-color var(--dur-fast) var(--ease-out);
}

.stage-upload :deep(.n-upload-dragger:hover) .drop-btn {
  background: var(--sakura-deep-hover);
}

.drop-note {
  margin: 8px 0 0;
  color: var(--faint);
  font-size: var(--fs-xs);
}

.stage {
  padding: 12px;
  text-align: left;
}

.stage-frame {
  position: relative;
  width: 100%;
  max-height: 58vh;
  overflow: hidden;
  border-radius: var(--r-photo);
  background: var(--sakura-mist);
}

.stage-blur,
.stage-img {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  /* 图片不裁切：按原始比例完整展示，允许留白 */
}

.stage-blur {
  filter: blur(22px) saturate(1.05);
  opacity: 0.55;
  transform: scale(1.04);
}

.stage-img {
  z-index: 1;
  opacity: 0;
  transform: scale(1.01);
  transition: opacity 420ms var(--ease-out), transform 620ms var(--ease-out);
}

.stage-frame.is-ready .stage-img {
  opacity: 1;
  transform: scale(1);
}

.stage-badges {
  position: absolute;
  left: 12px;
  bottom: 12px;
  z-index: 2;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.stage-chip {
  padding: 3px 9px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.92);
  color: var(--ink);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  backdrop-filter: blur(4px);
}

.stage-remove {
  position: absolute;
  top: 10px;
  right: 10px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border: 0;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.94);
  color: var(--ink);
  box-shadow: 0 4px 12px rgba(74, 43, 53, 0.16);
  cursor: pointer;
  transition: background-color var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out);
}

.stage-remove:hover {
  background: var(--sakura-deep);
  color: var(--on-accent);
}

.stage-remove:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.stage-caption {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 12px;
  margin: 10px 2px 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}

.stage-caption-hint {
  color: var(--faint);
}

/* ── 缩略图条 ─────────────────────────────────────────── */
.strip-card {
  padding: 14px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.strip-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.strip-title {
  color: var(--ink);
  font-size: var(--fs-sm);
  font-weight: 600;
}

.strip-title strong {
  color: var(--sakura-deep);
  font-variant-numeric: tabular-nums;
}

.strip-stats {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--faint);
  font-size: 12px;
}

.strip-stat.is-ok {
  color: var(--summer);
}

.strip-stat.is-error {
  color: var(--sakura-deep);
}

.strip-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(62px, 1fr));
  gap: 8px;
}

.strip-thumb {
  position: relative;
  aspect-ratio: 1;
  overflow: hidden;
  padding: 0;
  border: 2px solid transparent;
  border-radius: var(--r-sm);
  background: var(--surface-soft);
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out), transform var(--dur-fast) var(--ease-out);
}

.strip-thumb img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.strip-thumb:hover {
  border-color: var(--sakura);
}

.strip-thumb.is-active {
  border-color: var(--sakura-deep);
  transform: translateY(-1px);
}

.strip-state {
  position: absolute;
  left: 4px;
  top: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: var(--r-pill);
  background: rgba(255, 255, 255, 0.92);
  color: var(--muted);
  font-size: 10.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.strip-state.is-uploading {
  background: var(--sakura-deep);
  color: var(--on-accent);
}

.strip-state.is-ok {
  color: var(--summer);
}

.strip-state.is-error {
  color: var(--sakura-deep);
}

.strip-progress {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 3px;
  background: var(--sakura-deep);
  transition: width 200ms linear;
}

.file-errors {
  display: grid;
  gap: 8px;
  margin: 12px 0 0;
  padding: 12px 0 0;
  border-top: 1px dashed var(--line);
  list-style: none;
}

.file-error-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 10px;
  border-radius: var(--r-sm);
  background: var(--sakura-wash);
}

.file-error-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.file-error-copy strong {
  overflow: hidden;
  color: var(--ink);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-error-copy span {
  color: var(--sakura-deep);
  font-size: 11.5px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.file-error-item .link-btn {
  flex-shrink: 0;
  padding: 2px 4px;
}

/* ── 状态卡 ───────────────────────────────────────────── */
.status-card {
  padding: 14px 16px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.status-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink);
  font-size: var(--fs-sm);
  font-weight: 600;
}

.status-count {
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.status-bar {
  margin-top: 10px;
  height: 7px;
  overflow: hidden;
  border-radius: var(--r-pill);
  background: var(--sakura-pale);
}

.status-bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--sakura-deep);
  transition: width 240ms var(--ease-out);
}

.status-note {
  margin: 8px 0 0;
  color: var(--faint);
  font-size: var(--fs-xs);
  line-height: 1.6;
}

.status-file {
  overflow: hidden;
  margin: 9px 0 0;
  color: var(--muted);
  font-size: var(--fs-xs);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.error-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px;
  border: 1px solid var(--sakura);
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.error-title {
  margin: 0;
  color: var(--sakura-deep);
  font-size: var(--fs-16);
}

.error-note {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: var(--fs-xs);
  line-height: 1.65;
}

/* ── 完成卡 ───────────────────────────────────────────── */
.done-card {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  padding: 18px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.done-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 46px;
  height: 46px;
  border-radius: 50%;
  background: var(--summer-pale);
  color: var(--summer);
}

.done-body {
  flex: 1 1 200px;
  min-width: 0;
}

.done-title {
  margin: 0;
  color: var(--ink);
  font-size: var(--fs-16);
  font-weight: 600;
}

.done-note {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: var(--fs-sm);
  line-height: 1.6;
}

.done-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

/* ── 表单卡 ───────────────────────────────────────────── */
.form-card {
  padding: 20px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.form-card.aigc-card {
  border-top: 3px solid var(--sakura-deep);
}

.card-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 16px;
}

.section-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  border-radius: 50%;
  background: var(--sakura-pale);
  color: var(--sakura-deep);
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.card-head-copy {
  min-width: 0;
}

.card-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 2px 0 0;
  color: var(--ink);
  font-size: var(--fs-16);
  font-weight: 600;
}

.card-sub {
  margin: 3px 0 0;
  color: var(--faint);
  font-size: 12px;
  line-height: 1.6;
}

.draft-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: -4px 0 0;
  padding: 9px 11px;
  border-radius: var(--r-sm);
  background: var(--surface-soft);
}

.draft-status {
  color: var(--muted);
  font-size: 11.5px;
  line-height: 1.5;
}

.draft-bar .link-btn {
  flex-shrink: 0;
}

.draft-privacy {
  margin: 6px 2px 14px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.draft-actions {
  display: flex;
  flex-shrink: 0;
  gap: 12px;
}

.preflight-status {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0 0 14px;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  background: var(--sakura-wash);
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}

.preflight-risk {
  margin: 0 0 14px;
  font-size: 12px;
}

.preflight-risk :deep(.n-alert-body) {
  line-height: 1.65;
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 14px;
}

.field-grid + .field,
.field + .field-grid,
.field + .field,
.field-grid + .field-grid {
  margin-top: 12px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.field-label {
  color: var(--ink);
  font-size: 13px;
  font-weight: 500;
}

.field-hint {
  color: var(--faint);
  font-size: 11.5px;
  line-height: 1.6;
}

.field-error {
  margin: 6px 0 0;
  color: var(--sakura-deep);
  font-size: 12px;
  line-height: 1.6;
}

.legacy-collapse {
  margin-top: 8px;
  border-top: 1px dashed var(--line);
}

.legacy-collapse :deep(.n-collapse-item__header) {
  color: var(--muted);
  font-size: 12.5px;
}

/* ── AIGC 声明 ────────────────────────────────────────── */
.aigc-legal {
  margin-bottom: 14px;
  border-radius: var(--r-md);
  background: var(--surface-soft);
  color: var(--muted);
}

.aigc-legal p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.75;
}

.legal-link {
  color: var(--sakura-deep);
  text-decoration: underline;
  text-underline-offset: 0.18em;
}

.required-mark {
  margin-left: 6px;
  color: var(--sakura-deep);
  font-size: 11px;
  font-weight: 500;
}

.consent-link {
  align-self: flex-start;
  font-size: 11.5px;
  line-height: 1.6;
}

.aigc-choices {
  display: grid;
  gap: 8px;
  margin: 0 0 6px;
  padding: 0;
  border: 0;
}

.aigc-choices legend {
  padding: 0 0 6px;
}

.aigc-choice {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}

.aigc-choice:hover {
  border-color: var(--sakura);
}

.aigc-choice:focus-within {
  outline: 3px solid var(--focus-ring, rgba(201, 58, 99, 0.35));
  outline-offset: 2px;
}

.aigc-choice.is-checked {
  border-color: var(--sakura-deep);
  background: var(--sakura-wash);
}

.aigc-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.choice-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  flex-shrink: 0;
  margin-top: 1px;
  border: 1.5px solid var(--line-strong);
  border-radius: 50%;
  background: var(--surface);
  color: var(--on-accent);
  transition: border-color var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}

.aigc-choice.is-checked .choice-mark {
  border-color: var(--sakura-deep);
  background: var(--sakura-deep);
}

.choice-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.choice-body strong {
  color: var(--ink);
  font-size: 13.5px;
  font-weight: 600;
}

.choice-body small {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.6;
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 0;
  border-top: 1px dashed var(--line);
}

.switch-copy {
  min-width: 0;
}

.switch-title {
  color: var(--ink);
  font-size: 13px;
  font-weight: 500;
}

.switch-hint {
  margin: 3px 0 0;
  color: var(--faint);
  font-size: 11.5px;
  line-height: 1.65;
}

.consent-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 12px;
  padding: 11px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-soft);
}

.consent-row.is-error {
  border-color: var(--sakura);
  background: var(--sakura-wash);
}

.consent-row :deep(.n-checkbox__label) {
  font-size: 12.5px;
  line-height: 1.65;
}

.aigc-summary {
  margin: 10px 0 0;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  background: var(--sakura-wash);
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}


/* ── 提示卡 ───────────────────────────────────────────── */
.tips-card {
  padding: 18px 20px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.tips-title {
  margin: 0 0 12px;
  color: var(--ink);
  font-family: var(--display);
  font-size: 22px;
  font-weight: 400;
  letter-spacing: 0.02em;
}

.tips-list {
  display: grid;
  gap: 12px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.tips-list li {
  display: flex;
  gap: 10px;
}

.tips-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  flex-shrink: 0;
  margin-top: 2px;
  border-radius: 50%;
  background: var(--sakura-wash);
  color: var(--sakura-deep);
  font-size: 11px;
  font-weight: 600;
}

.tips-list strong {
  display: block;
  color: var(--ink);
  font-size: 13px;
  font-weight: 600;
}

.tips-list p {
  margin: 2px 0 0;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.7;
}

/* ── 近期发布（左列底部补位） ─────────────────────────── */
.recent-card {
  padding: 16px 18px 12px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.recent-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.recent-title {
  margin: 0;
  color: var(--ink);
  font-family: var(--font);
  font-size: 15px;
  font-weight: 600;
  letter-spacing: 0.01em;
}

.recent-more {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  color: var(--sakura-deep);
  font-size: var(--fs-xs);
  text-decoration: none;
  white-space: nowrap;
}

.recent-more:hover {
  color: var(--sakura);
}

.recent-sub {
  margin: 4px 0 10px;
  color: var(--faint);
  font-size: var(--fs-xs);
  line-height: 1.6;
}

.recent-list {
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.recent-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 6px;
  border-radius: var(--r-sm, 10px);
  text-decoration: none;
  transition: background var(--dur-fast) var(--ease-out);
}

.recent-item:hover,
.recent-item:focus-visible {
  background: var(--sakura-wash);
}

.recent-item:focus-visible {
  outline: 2px solid var(--sakura-deep);
  outline-offset: 1px;
}

.recent-thumb {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 50px;
  height: 50px;
  overflow: hidden;
  border-radius: 10px;
  background: var(--sakura-wash);
}

.recent-thumb img {
  width: 100%;
  height: 100%;
  /* 缩略图按原始比例完整显示，不裁切 */
  object-fit: contain;
}

.recent-body {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.recent-name {
  overflow: hidden;
  color: var(--ink);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.recent-meta {
  display: flex;
  gap: 8px;
  margin-top: 2px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.4;
}

.recent-season {
  color: var(--sakura-deep);
}

.legal-tag {
  display: inline-flex;
  align-items: center;
  height: 20px;
  padding: 0 8px;
  border-radius: var(--r-pill);
  background: var(--sakura-wash);
  color: var(--sakura-deep);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.02em;
}

/* ── 提交卡 ───────────────────────────────────────────── */
.submit-card {
  padding: 16px 18px 18px;
  border-radius: var(--r-card);
  background: var(--surface);
  box-shadow: var(--shadow-soft);
}

.submit-info {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 12px;
}

.submit-count {
  color: var(--muted);
  font-size: var(--fs-sm);
}

.submit-count strong {
  color: var(--ink);
  font-size: var(--fs-16);
  font-variant-numeric: tabular-nums;
}

.submit-size {
  color: var(--faint);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.license-summary {
  margin: 12px 0 0;
  padding: 10px 11px;
  border-radius: var(--r-sm);
  background: var(--surface-soft);
  color: var(--muted);
  font-size: 11.5px;
  line-height: 1.75;
}

.publish-confirm {
  margin-top: 10px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
}

.publish-confirm :deep(.n-checkbox__label) {
  color: var(--ink-soft);
  font-size: 12px;
  line-height: 1.65;
}

.submit-hint {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 10px 0 0;
  color: var(--sakura-deep);
  font-size: 12.5px;
  line-height: 1.6;
}

.submit-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 14px;
}

.submit-btn {
  min-width: 190px;
}

.submit-tip {
  margin: 10px 0 0;
  color: var(--faint);
  font-size: 11.5px;
  line-height: 1.65;
}

.link-btn {
  padding: 0;
  border: 0;
  background: none;
  color: var(--sakura-deep);
  font-size: 12px;
  cursor: pointer;
}

.link-btn:hover {
  text-decoration: underline;
}

.link-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  text-decoration: none;
}


/* ── Naive 主题贴合公共端樱粉（仅在投稿页覆盖，不改全局） ── */
.upload-page :deep(.n-button--primary-type) {
  --n-color: var(--sakura-deep);
  --n-color-hover: var(--sakura-deep-hover);
  --n-color-pressed: var(--sakura-deep-hover);
  --n-color-focus: var(--sakura-deep-hover);
  --n-border: 1px solid var(--sakura-deep);
  --n-border-hover: 1px solid var(--sakura-deep-hover);
  --n-border-pressed: 1px solid var(--sakura-deep-hover);
  --n-border-focus: 1px solid var(--sakura-deep-hover);
  --n-text-color: var(--on-accent);
  --n-text-color-hover: var(--on-accent);
  --n-text-color-pressed: var(--on-accent);
  --n-text-color-focus: var(--on-accent);
  --n-ripple-color: rgba(255, 255, 255, 0.18);
}

.upload-page :deep(.n-button--primary-type.n-button--disabled) {
  opacity: 0.55;
  --n-color: var(--sakura-deep);
  --n-border: 1px solid var(--sakura-deep);
  --n-text-color: var(--on-accent);
}

.upload-page :deep(.n-input) {
  --n-border-focus: 1px solid var(--sakura);
  --n-border-hover: 1px solid var(--sakura);
  --n-box-shadow-focus: 0 0 0 2px rgba(201, 58, 99, 0.16);
}

.upload-page :deep(.n-base-selection) {
  --n-border-focus: 1px solid var(--sakura);
  --n-border-hover: 1px solid var(--sakura);
  --n-box-shadow-focus: 0 0 0 2px rgba(201, 58, 99, 0.16);
}

.upload-page :deep(.n-switch) {
  --n-rail-color-active: var(--sakura-deep);
  --n-rail-color-focus: var(--sakura-deep);
  --n-button-color: var(--surface);
  --n-box-shadow-focus: 0 0 0 2px rgba(201, 58, 99, 0.28);
}

.upload-page :deep(.n-checkbox) {
  --n-checked-color: var(--sakura-deep);
  --n-checked-border-color: var(--sakura-deep);
  --n-border: 1px solid var(--line-strong);
  --n-border-hover: 1px solid var(--sakura);
  --n-box-shadow-focus: 0 0 0 2px rgba(201, 58, 99, 0.2);
}

.upload-page :deep(.n-upload-trigger) {
  display: block;
  width: 100%;
}

/* ── 响应式 ───────────────────────────────────────────── */
@media (max-width: 1100px) {
  .upload-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* 移动端隐藏「近期发布」补位卡，避免把页面拉长 */
@media (max-width: 900px) {
  .recent-card {
    display: none;
  }
}

@media (max-width: 860px) {
  .upload-hero {
    grid-template-columns: minmax(0, 1fr);
    gap: 18px;
  }

  .steps {
    flex-direction: row;
    overflow-x: auto;
    padding-bottom: 4px;
  }

  .step {
    flex: 0 0 auto;
  }
}

@media (max-width: 640px) {
  .upload-main {
    padding: 12px 0 48px;
  }

  .upload-shell {
    padding: 0 16px;
  }

  .hero-title {
    font-size: 44px;
  }

  .hero-lead {
    font-size: 16px;
  }

  .drop {
    padding: 44px 16px 40px;
  }

  .stage-frame {
    max-height: 52vh;
  }

  .field-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .strip-list {
    grid-template-columns: repeat(auto-fill, minmax(56px, 1fr));
  }

  .done-card {
    align-items: flex-start;
  }

  .done-actions {
    width: 100%;
  }

  .submit-actions {
    flex-direction: column-reverse;
  }

  .submit-btn {
    width: 100%;
  }

  .switch-row {
    gap: 10px;
  }
}

.license-picker-block {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px dashed var(--line, #f3dde5);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.license-choices {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px;
}

.license-choice-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--line, #f3dde5);
  background: var(--surface, #fff);
  color: var(--ink, #4a2b35);
  cursor: pointer;
  text-align: left;
  transition: border-color 0.16s ease, background 0.16s ease;
}

.license-choice-btn strong {
  font-size: 13px;
  font-weight: 600;
}

.license-choice-btn small {
  font-size: 11px;
  color: var(--muted, #8e6c77);
  line-height: 1.4;
}

.license-choice-btn.is-active {
  border-color: var(--sakura-deep, #c93a63);
  background: var(--sakura-mist, #fff6f9);
}

@media (prefers-reduced-motion: reduce) {
  .stage-img,
  .strip-thumb,
  .status-bar-fill {
    transition: none;
  }
}
</style>
