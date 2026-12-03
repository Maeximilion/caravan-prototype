#pragma once

#include "CoreMinimal.h"
#include "Engine/EngineBaseTypes.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/PlayerController.h"
#include "ZoneCommandState.h"
#include "ZoneProbe.generated.h"

class UNetConnection;

UCLASS()
class AZoneProbeController : public APlayerController
{
    GENERATED_BODY()

public:
    AZoneProbeController();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    int32 GetAcceptedRequests() const { return AcceptedRequests; }

private:
    UFUNCTION(Server, Reliable)
    void ServerProbe(int32 Sequence);

    UFUNCTION(Client, Reliable)
    void ClientReceipt(int32 Sequence);

    UFUNCTION(Server, Reliable)
    void ServerMoveTo(int32 Destination);

    UFUNCTION(Server, Reliable)
    void ServerUseSupply(FName Target);

    UFUNCTION(Client, Reliable)
    void ClientZoneCommandResult(EZoneCommandResult Result, int32 Position, int32 Supplies);

    bool CanRunZoneCommand() const;
    void ReportZoneCommand(const TCHAR* Command, const FString& Input, EZoneCommandResult Result,
        const FZoneCommandState& Before);
    void SendNextZoneCommand();

    FZoneCommandState CommandState;
    int32 NextZoneCommand = 0;
    bool bRunZoneCommands = false;
    bool bWaitingForZoneResult = false;

    float UntilProbe = 0.0f;
    int32 SentRequests = 0;
    int32 AcceptedRequests = 0;
    int32 ReceivedReceipts = 0;
    bool bSawBothPeers = false;
};

UCLASS()
class AZoneProbeMode : public AGameModeBase
{
    GENERATED_BODY()

public:
    AZoneProbeMode();
    virtual void StartPlay() override;
    virtual void EndPlay(const EEndPlayReason::Type EndPlayReason) override;
    virtual void PostLogin(APlayerController* NewPlayer) override;

private:
    struct FPeerBaseline
    {
        TWeakObjectPtr<UNetConnection> Connection;
        uint32 InBytes = 0;
        uint32 OutBytes = 0;
        int32 Requests = 0;
    };

    void OnTickStart(UWorld* World, ELevelTick TickType, float DeltaSeconds);
    void OnTickEnd(UWorld* World, ELevelTick TickType, float DeltaSeconds);
    void Report(double Elapsed, AZoneProbeController* ClientA, AZoneProbeController* ClientB);

    double TickStartedAt = 0.0;
    double PreviousTickStartedAt = 0.0;
    double WarmupStartedAt = 0.0;
    double SampleStartedAt = 0.0;
    FPeerBaseline Baselines[2];
    TArray<double> TickWorkMs;
    TArray<double> TickIntervalMs;
    bool bReported = false;
};
