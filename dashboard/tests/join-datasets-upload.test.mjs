import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

function setup() {
  const source = readFileSync(new URL('../src/views/JoinDatasets.vue', import.meta.url), 'utf8')
    .split('<script setup>')[1].split('</script>')[0].replace(/^import .*$/gm, '')
  const requests = []
  let uploadedDataset = null
  const context = vm.createContext({
    ref: value => ({ value }),
    computed: getter => ({ get value() { return getter() } }),
    reactive: value => value,
    watch() {},
    useRoute: () => ({query: {}}),
    useRouter: () => ({}),
    TextDecoder,
    encodeURIComponent,
    fetch: async (url, options = {}) => {
      requests.push({url, options})
      if (options.method === 'POST') {
        const payload = JSON.parse(options.body)
        uploadedDataset = {id: 'uploaded-dataset', name: payload.name}
        return {ok: true, json: async () => ({dataset: uploadedDataset})}
      }
      return {ok: true, json: async () => ({datasets: uploadedDataset ? [uploadedDataset] : []})}
    },
  })
  vm.runInContext(source + '\nglobalThis.subject={uploadFiles,datasets,qualityId,error,busy,uploading}', context)
  return {...context.subject, requests}
}

test('a later file failure still refreshes and selects an earlier successful upload', async () => {
  const ui = setup()
  const files = [
    {name: 'customers.csv', arrayBuffer: async () => new TextEncoder().encode('id,name').buffer},
    {name: 'orders.txt', arrayBuffer: async () => new TextEncoder().encode('ignored').buffer},
  ]
  const event = {target: {files, value: 'selected'}}

  await ui.uploadFiles(event)

  assert.equal(event.target.value, '')
  assert.deepEqual(ui.requests.map(request => request.options.method || 'GET'), ['POST', 'GET'])
  assert.equal(ui.datasets.value[0].id, 'uploaded-dataset')
  assert.equal(ui.qualityId.value, 'uploaded-dataset')
  assert.equal(ui.error.value, '只能导入 CSV 文件。')
  assert.equal(ui.busy.value, '')
  assert.equal(ui.uploading.value, '')
})
