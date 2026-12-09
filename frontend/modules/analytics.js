(() => {
  'use strict';
  const modules = window.F1Modules ||= {};
  if (modules.analytics) return;
  let initialized = false;
  let warned = false;

  function initAnalytics(config) {
    if (initialized) return;
    try {
      if (!config?.token?.trim()) {
        if (!warned && ['localhost', '127.0.0.1'].includes(location.hostname)) {
          warned = true;
          console.error('POSTHOG_PROJECT_TOKEN variable required by PostHog is missing or un-configured, this causes events to be silently missed. This error stops appearing once POSTHOG_PROJECT_TOKEN is configured');
        }
        return;
      }
      // Official asynchronous loader from posthog.com/docs/getting-started/install.
      !function(t,e){var o,n,p,r;e.__SV||(window.posthog && window.posthog.__loaded)||(window.posthog=e,e._i=[],e.init=function(i,s,a){function g(t,e){var o=e.split(".");2==o.length&&(t=t[o[0]],e=o[1]),t[e]=function(){t.push([e].concat(Array.prototype.slice.call(arguments,0)))}}p||((p=t.createElement("script")).type="text/javascript",p.crossOrigin="anonymous",p.async=!0,p.src=s.api_host.replace(".i.posthog.com","-assets.i.posthog.com")+"/static/array.js",p.onerror=function(){p=null},(r=t.getElementsByTagName("script")[0]).parentNode.insertBefore(p,r));var u=e;for(void 0!==a?u=e[a]=[]:a="posthog",u.people=u.people||[],Object.defineProperty(u,"toString",{configurable:!0,enumerable:!0,writable:!0,value:function(t){var e="posthog";return"posthog"!==a&&(e+="."+a),t||(e+=" (stub)"),e}}),Object.defineProperty(u.people,"toString",{configurable:!0,enumerable:!0,writable:!0,value:function(){return u.toString(1)+".people (stub)"}}),o="init capture register register_once register_for_session unregister unregister_for_session getFeatureFlag getFeatureFlagResult isFeatureEnabled reloadFeatureFlags updateEarlyAccessFeatureEnrollment getEarlyAccessFeatures on onFeatureFlags onSessionId getSurveys getActiveMatchingSurveys renderSurvey canRenderSurvey getNextSurveyStep identify setPersonProperties group resetGroups setPersonPropertiesForFlags resetPersonPropertiesForFlags setGroupPropertiesForFlags resetGroupPropertiesForFlags reset get_distinct_id getGroups get_session_id get_session_replay_url alias set_config startSessionRecording stopSessionRecording sessionRecordingStarted captureException loadToolbar get_property getSessionProperty createPersonProfile opt_in_capturing opt_out_capturing has_opted_in_capturing has_opted_out_capturing clear_opt_in_out_capturing debug".split(" "),n=0;n<o.length;n++)g(u,o[n]);e._i.push([i,s,a])},e.__SV=1)}(document,window.posthog||[]);
      if (!window.posthog.__loaded && !window.posthog._i?.length) {
        window.posthog.init(config.token, {
          api_host: config.apiHost || '/e',
          ui_host: config.uiHost || 'https://us.posthog.com',
          defaults: '2026-08-30',
          capture_pageview: true,
          capture_pageleave: 'if_capture_pageview',
          autocapture: true,
          capture_performance: { web_vitals: true },
          persistence: 'localStorage',
          session_recording: { maskAllInputs: true, recordCanvas: false }
        });
      }
      initialized = true;
    } catch {
      // Monitoring is optional, including when a browser blocks the SDK.
    }
  }

  function event(name, fields) {
    return properties => {
      if (!initialized) return;
      try {
        const allowed = {};
        for (const key of fields) allowed[key] = properties[key] ?? null;
        window.posthog.capture(name, allowed);
      } catch {
        // Capture must never interrupt a dashboard action.
      }
    };
  }

  const meeting = ['year', 'meeting_key', 'meeting_name', 'session_key'];
  modules.analytics = {
    initAnalytics,
    trackTabViewed: event('tab_viewed', ['tab', 'mode', ...meeting, 'session_name']),
    trackModeSwitched: event('mode_switched', ['mode', 'previous_mode', 'tab', 'session_key']),
    trackMeetingSelected: event('meeting_selected', meeting),
    trackSessionSelected: event('session_selected', [...meeting, 'session_name', 'session_type']),
    trackDriverSelected: event('driver_selected', ['driver_number', 'driver_code', 'context', 'session_key']),
    trackLivePlaybackToggled: event('live_playback_toggled', ['action', 'speed', 'session_key']),
    trackTrack3DOpened: event('track_3d_opened', ['open', 'session_key', 'meeting_name', 'mode'])
  };
})();
