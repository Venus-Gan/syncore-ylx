import {z} from 'zod';
import {
  Catalog,
  CommonSchemas,
  MessageProcessor,
  STRICT_VALIDATION,
  basicCatalog,
  injectBasicCatalogStyles,
} from '@a2ui/web_core/v1_0';
import {
  createComponentImplementation,
  type ReactCatalogComponent,
} from '@a2ui/react';

export const WORKBENCH_CATALOG_ID = 'https://syncore.local/catalogs/workbench/v1/catalog.json';

const WorkbenchTable = createComponentImplementation(
  {
    name: 'WorkbenchTable',
    schema: z.object({
      caption: CommonSchemas.DynamicString,
      columns: z.array(z.string()),
      rows: z.array(z.array(z.union([z.string(), z.number(), z.boolean(), z.null()]))),
    }),
  },
  ({props, accessibilityRef}) => (
    <div className="a2ui-table-shell">
      <div className="a2ui-table-caption">
        <span>{props.caption}</span>
        <span>{props.rows.length.toString().padStart(2, '0')} rows</span>
      </div>
      <div className="a2ui-table-scroll">
        <table ref={accessibilityRef} aria-label={props.caption}>
          <thead>
            <tr>{props.columns.map((column, index) => <th key={index}>{column}</th>)}</tr>
          </thead>
          <tbody>
            {props.rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {row.map((cell, cellIndex) => <td key={cellIndex}>{String(cell ?? '—')}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  ),
);

export const workbenchCatalog = new Catalog(
  WORKBENCH_CATALOG_ID,
  '1.0',
  [WorkbenchTable],
);

export function createWorkbenchProcessor(
  onAction?: (action: unknown) => void,
): MessageProcessor<ReactCatalogComponent> {
  injectBasicCatalogStyles();
  return new MessageProcessor<ReactCatalogComponent>(
    [basicCatalog, workbenchCatalog],
    onAction as never,
    {validationConfig: STRICT_VALIDATION},
  );
}
