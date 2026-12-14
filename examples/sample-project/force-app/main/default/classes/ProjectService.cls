public with sharing class ProjectService {
    // Priority__c is mentioned only in this comment, so it is not reported.
    public static List<Project__c> activeProjects() {
        return [SELECT Id, Status__c FROM Project__c WHERE Status__c = 'Active'];
    }

    public static Boolean isActive(Project__c p) {
        return p.Status__c == 'Active';
    }

    public static String statusLabel() {
        return Schema.Project__c.Status__c.getDescribe().getLabel();
    }
}
