{{- define "agents.preflight" -}}
- name: check-dependencies
  image: "{{ .Values.api.image.repository }}@{{ .Values.api.image.digest }}"
  imagePullPolicy: {{ .Values.api.image.pullPolicy }}
  command: ["python", "-m", "deploy.preflight"]
  securityContext:
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    runAsNonRoot: true
    capabilities: {drop: ["ALL"]}
    seccompProfile: {type: RuntimeDefault}
  resources:
    {{- toYaml .Values.api.resources | nindent 4 }}
  env:
    - name: PLATFORM_DATABASE_HOST
      value: {{ .Values.networkPolicy.databaseHost | quote }}
    - name: PLATFORM_RABBITMQ_HOST
      value: {{ .Values.networkPolicy.rabbitmqHost | quote }}
    - name: PLATFORM_STORAGE_BACKEND_CONFIG
      value: "/etc/agents-platform/{{ .Values.storageBackendConfigKey }}"
    - name: PLATFORM_CUSTOM_CA_BUNDLE
      value: "/etc/ssl/custom/{{ .Values.customCaBundleKey }}"
    - name: RABBITMQ_URL
      valueFrom:
        secretKeyRef:
          name: {{ .Values.env.existingSecret }}
          key: RABBITMQ_URL
  volumeMounts:
    - name: platform-data
      mountPath: /var/lib/agents-platform
    - name: postgres-dsn
      mountPath: /etc/agents-platform/postgres.dsn
      subPath: postgres.dsn
      readOnly: true
    - name: storage-backend-config
      mountPath: /etc/agents-platform/{{ .Values.storageBackendConfigKey }}
      subPath: {{ .Values.storageBackendConfigKey }}
      readOnly: true
    - name: custom-ca-bundle
      mountPath: /etc/ssl/custom
      readOnly: true
{{- end -}}

{{- define "agents.privateHosts" -}}
- ip: {{ trimSuffix "/32" (first .Values.networkPolicy.databaseCidrs) | quote }}
  hostnames: [{{ .Values.networkPolicy.databaseHost | quote }}]
- ip: {{ trimSuffix "/32" (first .Values.networkPolicy.rabbitmqCidrs) | quote }}
  hostnames: [{{ .Values.networkPolicy.rabbitmqHost | quote }}]
{{- end -}}
