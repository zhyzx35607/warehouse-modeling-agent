import { createServer } from 'vite'
import { join } from 'node:path'
const root='/data/factory-workspaces/auto-20261215-warehouse-current-ci-recovery'
const harnessConfig={root:join(root,'dashboard'),logLevel:'error',cacheDir:'/tmp/test-vite-cache',plugins:[{name:'x',enforce:'pre',load(id){ console.log('LOAD',id); if(id!==join(root,'dashboard/src/main.js')) return; return `import {createApp, h} from 'vue'; import ModelLineagePanel from '/src/components/ModelLineagePanel.vue'; createApp({render: () => h(ModelLineagePanel,{blueprint:${JSON.stringify({tables:[{name:'isolated_sales',layer:'ADS',columns:[{name:'quantity'}]}],relationships:[]})}})}).mount('#app')` }}]}
const s=await createServer({...harnessConfig,server:{host:'127.0.0.1',port:5174,proxy:{'/api':{target:'http://127.0.0.1:1'}}}}); await s.listen(); console.log('READY');
setTimeout(()=>{},100000)
