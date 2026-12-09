import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/studio', name: 'WarehouseStudio', component: () => import('../views/Studio.vue') },
  { path: '/join-datasets', name: 'JoinDatasets', component: () => import('../views/JoinDatasets.vue') },
  { path: '/pivot-explorer', name: 'PivotExplorer', component: () => import('../views/PivotExplorer.vue') },
  { path: '/data-dictionary', name: 'DataDictionary', component: () => import('../views/DataDictionary.vue') },
  { path: '/dbt-scaffold', name: 'DbtScaffold', component: () => import('../views/DbtScaffold.vue') },
  { path: '/demo', name: 'OfflineDemo', component: () => import('../views/Demo.vue') },
  { path: '/revenue-drivers', name: 'RevenueDrivers', component: () => import('../views/RevenueDrivers.vue') },
  { path: '/inventory-planner', name: 'InventoryPlanner', component: () => import('../views/InventoryPlanner.vue') },
  { path: '/customer-segments', name: 'CustomerSegments', component: () => import('../views/CustomerSegments.vue') },
  { path: '/cohort-explorer', name: 'CohortExplorer', component: () => import('../views/CohortExplorer.vue') },
  { path: '/conversion-funnels', name: 'ConversionFunnels', component: () => import('../views/ConversionFunnels.vue') },
  { path: '/live', name: 'LiveHome', component: () => import('../views/Home.vue') },
  {
    path: '/',
    name: 'Home',
    component: () => import('../views/Demo.vue'),
  },
  {
    path: '/task/:id',
    name: 'TaskMonitor',
    component: () => import('../views/TaskMonitor.vue'),
  },
  {
    path: '/task/:id/clarify',
    name: 'Clarifications',
    component: () => import('../views/Clarifications.vue'),
  },
  {
    path: '/task/:id/approve',
    name: 'Approvals',
    component: () => import('../views/Approvals.vue'),
  },
  {
    path: '/task/:id/approval/:approvalId',
    name: 'ApprovalDetail',
    component: () => import('../views/ApprovalDetail.vue'),
  },
  {
    // DesignPlan.vue is a full page — "打开设计页面" must land on the
    // design, not on the approval page (the T-03 redirect sent users to
    // 方案审批 by mistake).
    path: '/task/:id/design',
    name: 'DesignPlan',
    component: () => import('../views/DesignPlan.vue'),
  },
  {
    path: '/task/:id/report',
    name: 'Report',
    component: () => import('../views/Report.vue'),
  },
  {
    path: '/task/:id/assets',
    name: 'AssetsMap',
    component: () => import('../views/AssetsMap.vue'),
  },
  {
    path: '/tasks',
    name: 'TasksOverview',
    component: () => import('../views/TasksOverview.vue'),
  },
  {
    path: '/catalog',
    name: 'DataCatalog',
    component: () => import('../views/DataCatalog.vue'),
  },
  {
    path: '/metrics',
    name: 'MetricLibrary',
    component: () => import('../views/MetricLibrary.vue'),
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

export default router
