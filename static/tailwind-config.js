globalThis.tailwind = globalThis.tailwind || {};
    globalThis.tailwind.config = {
      theme: {
        extend: {
          colors: {
            'ivory': '#F8F9F7',
            'forest': '#0F3D2E',
            'forest-hover': '#16523E',
            'emerald': '#1E7E5C',
            'sage-soft': '#EAF2EE',
            'sage-tint': '#F1F5F2',
            'charcoal': '#141A17',
            'slate-muted': '#5A6560',
            'hairline': '#E2E8E4',
            'hairline-strong': '#CED8D2',
            'warn-bg': '#FDF4E3',
            'warn-ink': '#8A5600',
            'err-red': '#D93636',
            'err-bg': '#FFF1F0',
          },
          fontFamily: {
            'display': ['"Plus Jakarta Sans"', '"Inter"', 'sans-serif'],
            'body': ['"Inter"', 'system-ui', 'sans-serif'],
            'mono': ['"Source Code Pro"', 'monospace'],
          },
        },
      },
    };
