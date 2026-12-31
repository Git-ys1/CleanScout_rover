import { profile } from '../../../shared/navigation-profile.mjs'

export const layout = {
  navbar: [{ type: 'settings', id: 'settings_default' }, ...profile.layers.map(({ type, id }) => ({ type, id }))],
  view: structuredClone(profile.view),
  settings_default: { fixed_frame: profile.fixedFrame, background_color: profile.background },
  ...Object.fromEntries(profile.layers.map(({ id, settings }) => [id, structuredClone(settings)])),
}
