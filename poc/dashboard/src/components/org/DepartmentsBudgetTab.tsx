import React, { useMemo, useState } from 'react';
import { Table, Button, Form, Input, InputNumber, Select, Tag, Progress, Typography, Card, Space } from 'antd';
import { PlusOutlined, CloseOutlined } from '@ant-design/icons';
import { Department } from '../../types/auth';
import { useTranslation } from '../../i18n';

const { Text, Title } = Typography;

interface DepartmentTreeNode extends Department {
  children?: DepartmentTreeNode[];
}

export interface DepartmentsBudgetTabProps {
  departments: Department[];
  loading: boolean;
  onCreateDepartment: (values: any) => Promise<void>;
  creating: boolean;
  onManageTeam: (departmentId: string) => void;
}

const UNIT_COLORS: Record<string, string> = {
  DEPARTMENT: 'blue',
  GROUP: 'purple',
  TEAM: 'green',
};

function buildHierarchyTree(items: Department[]): DepartmentTreeNode[] {
  const byId = new Map<string, DepartmentTreeNode>();
  items.forEach((d) => byId.set(d.id, { ...d }));
  const roots: DepartmentTreeNode[] = [];
  byId.forEach((node) => {
    if (node.parent_department_id && byId.has(node.parent_department_id)) {
      const parent = byId.get(node.parent_department_id)!;
      parent.children = parent.children ? [...parent.children, node] : [node];
    } else {
      roots.push(node);
    }
  });
  return roots;
}

export const DepartmentsBudgetTab: React.FC<DepartmentsBudgetTabProps> = ({
  departments,
  loading,
  onCreateDepartment,
  creating,
  onManageTeam,
}) => {
  const { t } = useTranslation();
  const [showCreateDept, setShowCreateDept] = useState<boolean>(false);
  const [selectedUnitType, setSelectedUnitType] = useState<'DEPARTMENT' | 'GROUP' | 'TEAM'>('DEPARTMENT');
  const [createDeptForm] = Form.useForm();

  const treeData = useMemo(() => buildHierarchyTree(departments), [departments]);

  const parentOptions = useMemo(() => {
    const requiredParentType = selectedUnitType === 'GROUP' ? 'DEPARTMENT' : selectedUnitType === 'TEAM' ? 'GROUP' : null;
    if (!requiredParentType) return [];
    return departments
      .filter((d) => (d.unit_type || 'DEPARTMENT').toUpperCase() === requiredParentType)
      .map((d) => {
        const remaining = d.remaining_unallocated_budget_usd ?? Math.max(0, d.monthly_budget_usd - (d.allocated_children_budget_usd || 0));
        return {
          value: d.id,
          label: `${d.name} ($${remaining.toFixed(2)} ${t('departments.availableSuffix')} / $${d.monthly_budget_usd.toFixed(2)})`,
        };
      });
  }, [departments, selectedUnitType, t]);

  const handleUnitTypeChange = (value: 'DEPARTMENT' | 'GROUP' | 'TEAM') => {
    setSelectedUnitType(value);
    createDeptForm.setFieldValue('parent_department_id', undefined);
  };

  const handleFinish = async (values: any) => {
    await onCreateDepartment(values);
    createDeptForm.resetFields();
    setSelectedUnitType('DEPARTMENT');
    setShowCreateDept(false);
  };

  return (
    <div style={{ marginTop: 8 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
        <Text style={{ color: '#c9d1d9', fontSize: 13 }}>{t('departments.title')}</Text>
        <Button
          type="primary"
          size="small"
          icon={showCreateDept ? <CloseOutlined /> : <PlusOutlined />}
          onClick={() => setShowCreateDept(!showCreateDept)}
          style={{ background: '#10b981', borderColor: '#10b981', fontWeight: 600 }}
        >
          {showCreateDept ? t('departments.cancelNew') : t('departments.newDepartment')}
        </Button>
      </div>

      {showCreateDept && (
        <Card
          style={{ background: '#0d1117', borderColor: '#30363d', marginBottom: 16, borderRadius: 8 }}
          styles={{ body: { padding: '16px' } }}
        >
          <Title level={5} style={{ color: '#f0f6fc', marginTop: 0, marginBottom: 12 }}>
            {t('departments.addTitle')}
          </Title>
          <Form
            form={createDeptForm}
            layout="vertical"
            onFinish={handleFinish}
            initialValues={{ unit_type: 'DEPARTMENT', monthly_budget_usd: 100, budget_action: 'HARD_STOP' }}
          >
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1.5fr 1fr 1fr', gap: 12 }}>
              <Form.Item
                name="unit_type"
                label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.unitTypeLabel')}</Text>}
              >
                <Select
                  onChange={handleUnitTypeChange}
                  options={[
                    { label: t('departments.unitDepartment'), value: 'DEPARTMENT' },
                    { label: t('departments.unitGroup'), value: 'GROUP' },
                    { label: t('departments.unitTeam'), value: 'TEAM' },
                  ]}
                />
              </Form.Item>

              <Form.Item
                name="name"
                label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.nameLabel')}</Text>}
                rules={[{ required: true, message: t('departments.nameRequired') }]}
              >
                <Input
                  placeholder={t('departments.namePlaceholder')}
                  style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
                />
              </Form.Item>

              <Form.Item
                name="monthly_budget_usd"
                label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.budgetLabel')}</Text>}
                rules={[{ required: true, message: t('departments.budgetRequired') }]}
              >
                <InputNumber
                  min={0}
                  style={{ width: '100%', background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
                />
              </Form.Item>

              <Form.Item
                name="budget_action"
                label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.actionLabel')}</Text>}
              >
                <Select
                  options={[
                    { label: t('departments.hardStop'), value: 'HARD_STOP' },
                    { label: t('departments.alertOnly'), value: 'ALERT_ONLY' },
                  ]}
                />
              </Form.Item>
            </div>

            {selectedUnitType !== 'DEPARTMENT' && (
              <Form.Item
                name="parent_department_id"
                label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.parentUnitLabel')}</Text>}
                rules={[{ required: true, message: t('departments.parentUnitRequired') }]}
              >
                <Select placeholder={t('departments.parentUnitPlaceholder')} options={parentOptions} />
              </Form.Item>
            )}

            <Form.Item
              name="description"
              label={<Text style={{ color: '#c9d1d9', fontSize: 12 }}>{t('departments.descLabel')}</Text>}
              style={{ marginBottom: 12 }}
            >
              <Input
                placeholder={t('departments.descPlaceholder')}
                style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
              />
            </Form.Item>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button size="small" onClick={() => setShowCreateDept(false)}>
                {t('common.cancel')}
              </Button>
              <Button
                type="primary"
                size="small"
                htmlType="submit"
                loading={creating}
                style={{ background: '#10b981', borderColor: '#10b981' }}
              >
                {t('departments.saveButton')}
              </Button>
            </div>
          </Form>
        </Card>
      )}

      <Table<DepartmentTreeNode>
        dataSource={treeData}
        rowKey="id"
        loading={loading}
        pagination={false}
        size="small"
        expandable={{ defaultExpandAllRows: true }}
        columns={[
          {
            title: t('departments.tableColName'),
            dataIndex: 'name',
            key: 'name',
            render: (name: string, record: DepartmentTreeNode) => {
              const uType = (record.unit_type || 'DEPARTMENT').toUpperCase();
              return (
                <Space direction="vertical" size={0}>
                  <Space size={6}>
                    <Tag color={UNIT_COLORS[uType] || 'default'} style={{ margin: 0, fontSize: 10 }}>
                      {uType}
                    </Tag>
                    <span style={{ fontWeight: 600, color: '#f0f6fc' }}>{name}</span>
                  </Space>
                  {record.description && (
                    <div style={{ fontSize: 11, color: '#8b949e' }}>{record.description}</div>
                  )}
                </Space>
              );
            },
          },
          {
            title: t('departments.tableColBudget'),
            key: 'budget',
            render: (_: any, record: DepartmentTreeNode) => {
              const pct =
                record.monthly_budget_usd > 0
                  ? Math.min(100, Math.round((record.current_spend_usd / record.monthly_budget_usd) * 100))
                  : 0;
              const strokeColor = pct >= 90 ? '#ef4444' : pct >= 70 ? '#f59e0b' : '#10b981';
              const uType = (record.unit_type || 'DEPARTMENT').toUpperCase();
              const allocated = record.allocated_children_budget_usd ?? 0;
              const remaining = record.remaining_unallocated_budget_usd ?? Math.max(0, record.monthly_budget_usd - allocated);
              return (
                <div style={{ minWidth: 190 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, marginBottom: 2 }}>
                    <span style={{ color: '#f0f6fc' }}>${record.current_spend_usd.toFixed(2)}</span>
                    <span style={{ color: '#8b949e' }}>
                      / ${record.monthly_budget_usd.toFixed(2)} ({pct}%)
                    </span>
                  </div>
                  <Progress percent={pct} size="small" strokeColor={strokeColor} showInfo={false} />
                  {uType !== 'TEAM' && allocated > 0 && (
                    <div style={{ fontSize: 10, color: '#8b949e', marginTop: 2 }}>
                      {t('departments.allocatedToChildren')}: ${allocated.toFixed(2)} · {t('departments.unallocatedBudget')}: ${remaining.toFixed(2)}
                    </div>
                  )}
                </div>
              );
            },
          },
          {
            title: t('departments.tableColAction'),
            dataIndex: 'budget_action',
            key: 'budget_action',
            width: 140,
            render: (action: string) => (
              <Tag color={action === 'HARD_STOP' ? 'error' : 'warning'}>{action}</Tag>
            ),
          },
          {
            title: t('departments.tableColActions'),
            key: 'actions',
            width: 130,
            render: (_: any, record: DepartmentTreeNode) => (
              <Button
                size="small"
                type="link"
                onClick={() => onManageTeam(record.id)}
                style={{ padding: 0, color: '#58a6ff' }}
              >
                {t('departments.manageTeam')}
              </Button>
            ),
          },
        ]}
      />
    </div>
  );
};

export default DepartmentsBudgetTab;
