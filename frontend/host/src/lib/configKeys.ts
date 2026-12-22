// The config keys each question type uses. This mirrors CONFIG_KEYS_BY_TYPE in
// backend/app/schemas/image_refs.py: keep the two in step when a type is added.
//
// An editor must (a) save from the question's stored config, overwriting only the keys
// it manages, so keys it does not know about are never silently deleted, and (b) on a
// type change, drop every key the new type does not use, so the saved config is valid
// for it. `dropForeignConfigKeys` is (b).

const PROMPT_IMAGE_KEYS = ['prompt_image_id', 'prompt_image_alt'] as const;

export const CONFIG_KEYS_BY_TYPE: Record<string, readonly string[]> = {
  multiple_choice: ['options', 'option_image_ids', ...PROMPT_IMAGE_KEYS],
  multi_select: ['options', 'option_image_ids', ...PROMPT_IMAGE_KEYS],
  fill_in_the_blank: ['maxLength', ...PROMPT_IMAGE_KEYS],
  true_false: [...PROMPT_IMAGE_KEYS],
  numeric_estimate: ['min', 'max', 'unit', ...PROMPT_IMAGE_KEYS],
  image_labeling: ['canvas_image_id', 'canvas_image_alt', 'spots', 'labels'],
};

/** The stored config minus every key `newType` does not use. Unknown types pass through. */
export function dropForeignConfigKeys(
  config: Record<string, unknown>,
  newType: string,
): Record<string, unknown> {
  const allowed = CONFIG_KEYS_BY_TYPE[newType];
  if (!allowed) return { ...config };
  return Object.fromEntries(Object.entries(config).filter(([key]) => allowed.includes(key)));
}
