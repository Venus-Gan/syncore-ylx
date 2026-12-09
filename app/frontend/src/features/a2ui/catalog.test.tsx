import {describe, expect, it} from 'vitest';
import {createWorkbenchProcessor, WORKBENCH_CATALOG_ID} from './catalog';

const tableMessage = {
  version: '1.0',
  createSurface: {
    surfaceId: 'metrics-test',
    catalogId: 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json',
    components: [
      {id: 'root', component: 'Column', children: ['metrics']},
      {
        id: 'metrics',
        component: 'WorkbenchTable',
        '@catalogId': WORKBENCH_CATALOG_ID,
        caption: 'Run telemetry',
        columns: ['阶段', '状态'],
        rows: [['推理', '完成']],
      },
    ],
  },
};

describe('workbench A2UI catalog', () => {
  it('accepts a trusted WorkbenchTable', () => {
    const processor = createWorkbenchProcessor();
    const errors = processor.processMessagesWithErrors([tableMessage]);
    expect(errors).toEqual([]);
    expect(processor.model.surfacesMap.has('metrics-test')).toBe(true);
  });

  it('rejects undeclared executable or unknown components', () => {
    const processor = createWorkbenchProcessor();
    const invalid = structuredClone(tableMessage);
    invalid.createSurface.components[1].component = 'Script';
    const errors = processor.processMessagesWithErrors([invalid]);
    expect(errors.length).toBeGreaterThan(0);
  });
});
